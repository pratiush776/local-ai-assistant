"""People — Phase 5 inc 3: the harvest floor (silent-vs-ask decision + the ask surface).

The floor turns a retired thread's person-facts into People notes safely. The silent
branch is DETERMINISTIC and conservative: a fact is written without asking only when its
grounding quote, a confirmed handle, and exactly one curated person all meet in the SAME
user message of an untainted thread. Everything else is an Inbox ask the user approves, and
a fact about nobody curated falls back to memory. These tests pin the wrong-person cases
the advisor flagged (substring names, a second contact's address elsewhere in the thread),
the taint/paste/assistant-line guards, and the atomic silent write on a real file DB.
"""

import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from assistant.agent import engine
from assistant.conversations import people_harvest as ph
from assistant.conversations import store as convstore
from assistant.jobs import inbox
from assistant.knowledge import rag
from assistant.people import schema
from assistant.people import store as people
from assistant.tools import store


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(rag, "embed", lambda texts, *a, **k: np.zeros((len(texts), 4)))
    with store.temporary_database() as conn:
        yield conn


def _msg(role, content, own=None):
    return SimpleNamespace(
        role=role, content=content, own=content if own is None else own
    )


def _tool(trusted, ran=True):
    return SimpleNamespace(
        kind="tool", payload={"trusted": trusted, "ms": 5 if ran else None}
    )


def _seed_sam(db, address="sam@work.com", confirmed=True):
    pid = people.create_person("Sam")
    people.add_handle(pid, address, confirmed=confirmed)
    return pid


# ---------- thread_is_clean ----------


def test_clean_is_only_broken_by_an_untrusted_result_that_ran():
    assert ph.thread_is_clean([]) is True
    assert ph.thread_is_clean([_tool(trusted=True)]) is True
    # a refused/declined untrusted read (ms is None) never happened, so it does not taint
    assert ph.thread_is_clean([_tool(trusted=False, ran=False)]) is True
    assert ph.thread_is_clean([_tool(trusted=False, ran=True)]) is False


# ---------- decide_fact: the silent target ----------


def test_silent_when_handle_quote_and_one_person_meet_in_one_message(db):
    pid = _seed_sam(db)
    msgs = [_msg("user", "Sam (sam@work.com) just adopted a dog.")]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) == pid


def test_a_substring_name_never_resolves_a_silent_target(db):
    # "Sam" must not match the curated "Mark Samson" (resolve_exact, not find).
    mark = people.create_person("Mark Samson")
    people.add_handle(mark, "mark@x.com", confirmed=True)
    msgs = [_msg("user", "Mark Samson (mark@x.com) said Sam is allergic to peanuts.")]
    assert ph.decide_fact("Sam", "Sam is allergic to peanuts", msgs, clean=True) is None


def test_a_second_contacts_address_elsewhere_cannot_aim_the_note(db):
    # Two people named Sam. Sam A's confirmed address is in message 1; the fact about Sam B
    # is in message 2 with no address. The silent target must be None (-> ask), not Sam A.
    a = people.create_person("Sam")
    people.add_handle(a, "sama@x.com", confirmed=True)
    people.create_person("Sam")  # Sam B, no handle here
    msgs = [
        _msg("user", "Had lunch with Sam (sama@x.com)."),
        _msg("user", "Sam is allergic to peanuts."),
    ]
    assert ph.decide_fact("Sam", "Sam is allergic to peanuts", msgs, clean=True) is None


def test_no_silent_write_from_a_tainted_thread(db):
    _seed_sam(db)
    msgs = [_msg("user", "Sam (sam@work.com) just adopted a dog.")]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=False) is None


def test_evidence_in_an_assistant_line_is_not_the_users_own(db):
    _seed_sam(db)
    msgs = [
        _msg("user", "Tell me about Sam (sam@work.com)."),
        _msg("assistant", "Sam just adopted a dog."),  # a line an injection could write
    ]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) is None


def test_a_pasted_or_quoted_message_goes_to_ask(db):
    _seed_sam(db)
    msgs = [
        _msg(
            "user",
            "From: sam@work.com\nSubject: hi\n\nSam just adopted a dog.",
        )
    ]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) is None


def test_a_fact_in_a_long_pasted_text_is_not_the_users_own(db):
    _seed_sam(db)
    typed = "What does Sam (sam@work.com) want?"
    msgs = [_msg("user", f"{typed}\nSam just adopted a dog.", own=typed)]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) is None


@pytest.mark.parametrize(
    "pasted", ["Reach me at sam@work.com", "From: sam@work.com\nSubject: hi"]
)
def test_what_was_pasted_beside_a_typed_fact_never_makes_it_silent(db, pasted):
    # The address only in the paste is not the user vouching for it; a quoted header in
    # the paste sends the fact to an ask even beside a typed address.
    _seed_sam(db)
    typed = "Sam just adopted a dog."
    if pasted.startswith("From:"):
        typed += " Tell sam@work.com."
    msgs = [_msg("user", f"{typed}\n{pasted}", own=typed)]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) is None


def test_an_unconfirmed_handle_does_not_license_a_silent_write(db):
    _seed_sam(db, confirmed=False)
    msgs = [_msg("user", "Sam (sam@work.com) just adopted a dog.")]
    assert ph.decide_fact("Sam", "adopted a dog", msgs, clean=True) is None


# ---------- the atomic silent write ----------


def test_silent_write_adds_the_note_and_an_accepted_row_once(db):
    pid = _seed_sam(db)
    out = ph._write_silently("thread:1", "Sam", "Sam has a dog", "Sam has a dog", pid)
    assert out == "silent"
    assert people.note_count(pid) == 1
    key = people.proposal_key("thread:1", "Sam has a dog", "Sam")
    assert people.proposal_state(key)["state"] == "accepted"
    # a replay writes nothing more
    assert ph._write_silently(
        "thread:1", "Sam", "Sam has a dog", "Sam has a dog", pid
    ) == ("handled")
    assert people.note_count(pid) == 1


def test_silent_write_is_atomic_on_a_file_database(tmp_path, monkeypatch):
    # temporary_database shares one in-memory connection; a FILE database takes a real
    # write lock, so a hidden nested connection would deadlock here but not in memory.
    path = tmp_path / "people.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(rag, "embed", lambda texts, *a, **k: np.zeros((len(texts), 4)))
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        schema.create(conn)
    pid = people.create_person("Sam")
    assert (
        ph._write_silently("thread:1", "Sam", "Sam has a dog", "x dog", pid) == "silent"
    )
    assert people.note_count(pid) == 1


# ---------- harvest_fact routing ----------


def _fact(
    thread_id="src-1", subject="Sam", essence="Sam has a dog", evidence="has a dog"
):
    thread = SimpleNamespace(thread_id=thread_id)
    msgs = [_msg("user", "Sam (sam@work.com) has a dog.")]
    return thread, msgs


def test_a_ledger_row_short_circuits_the_route(db):
    pid = _seed_sam(db)
    thread, msgs = _fact()
    # pre-record the fact as declined: a re-harvest must do nothing, whatever the route.
    key = people.proposal_key("thread:src-1", "has a dog", "Sam")
    people.record_proposal(
        source="thread:src-1",
        evidence="has a dog",
        subject="Sam",
        kind="note",
        person_id=pid,
        state="pending",
    )
    people.resolve_proposal(key, state="declined")
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=True,
        db_path=db,
    )
    assert out == "handled"


def test_a_fact_about_nobody_curated_falls_back_to_memory(db):
    thread, msgs = _fact(subject="Jenny")
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Jenny",
        essence="Jenny loves pottery",
        evidence="loves pottery",
        can_ask=True,
        db_path=db,
    )
    assert out == "fallback"


def test_the_ask_cap_sends_an_overflow_fact_to_memory(db):
    # An unconfirmed handle keeps this off the silent path (which the cap does not gate);
    # it is a would-be ask, and with the cap reached (can_ask=False) it falls back to memory.
    _seed_sam(db, confirmed=False)
    thread, msgs = _fact()
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=False,
        db_path=db,
    )
    assert out == "fallback"  # not lost — the caller writes it to memory


def test_with_silent_off_a_curated_person_fact_becomes_an_ask(
    db, tmp_path, monkeypatch
):
    monkeypatch.setattr(ph, "SILENT_HARVEST_ENABLED", False)
    pid = _seed_sam(db)
    conv = tmp_path / "conv.db"
    thread = SimpleNamespace(thread_id="src-9")
    msgs = [_msg("user", "Sam (sam@work.com) has a dog.")]
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=True,
        db_path=conv,
    )
    assert out == "asked"
    jobs = convstore.list_threads(jobs=True, db_path=conv)
    assert len(jobs) == 1
    waiting = engine.pending_approval(jobs[0].thread_id, db_path=conv)
    assert waiting["name"] == "update_person"
    assert waiting["args"]["person_id"] == pid
    key = people.proposal_key("thread:src-9", "has a dog", "Sam")
    assert people.proposal_state(key)["state"] == "pending"


def test_the_ask_surfaces_its_origin_to_the_inbox(db, tmp_path, monkeypatch):
    # The ask carries where the fact came from — the conversation, the person, the proposed
    # note and the user's own sentence — as the item's `about`, so the Inbox card can show
    # its source (PM, 2026-12-03). Not tainted here: the thread is clean.
    monkeypatch.setattr(ph, "SILENT_HARVEST_ENABLED", False)
    _seed_sam(db)
    conv = tmp_path / "conv.db"
    thread = SimpleNamespace(thread_id="src-origin")
    out = ph.harvest_fact(
        thread,
        [_msg("user", "Sam (sam@work.com) has a dog.")],
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=True,
        db_path=conv,
    )
    assert out == "asked"
    [item] = inbox.items(db_path=conv)
    assert item.job_id == ph.HARVEST_JOB_ID
    assert item.about == {
        "source_thread": "src-origin",
        "subject": "Sam",
        "note": "Sam has a dog",
        "evidence": "has a dog",
        "tainted": False,
    }


def test_with_silent_on_a_safe_fact_is_written_without_asking(db, monkeypatch):
    monkeypatch.setattr(ph, "SILENT_HARVEST_ENABLED", True)
    pid = _seed_sam(db)
    thread = SimpleNamespace(thread_id="src-10")
    msgs = [_msg("user", "Sam (sam@work.com) has a dog.")]
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=True,
        db_path=db,
    )
    assert out == "silent"
    assert people.note_count(pid) == 1


def test_with_silent_on_an_unsafe_fact_still_asks(db, tmp_path):
    # Silent is ON by default now. An unconfirmed handle fails the silent guard, so a
    # curated-person fact still becomes an ask — never a silent write.
    pid = _seed_sam(db, confirmed=False)
    conv = tmp_path / "conv.db"
    thread = SimpleNamespace(thread_id="src-11")
    msgs = [_msg("user", "Sam (sam@work.com) has a dog.")]
    out = ph.harvest_fact(
        thread,
        msgs,
        [],
        subject="Sam",
        essence="Sam has a dog",
        evidence="has a dog",
        can_ask=True,
        db_path=conv,
    )
    assert out == "asked"
    assert people.note_count(pid) == 0  # nothing written silently
