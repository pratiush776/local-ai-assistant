"""Trust rides on confirmed handles (Phase 1 commit 3), proved end to end through the
engine with a REAL People store — so confirming and removing a contact actually move the
trust list — and a scripted model. `known_contacts()` is deliberately NOT monkeypatched
here (that is the whole point): the engine reads it live.

The walkthrough's closing step: an invitation to Mark is approved, but Mark is removed from
People during the approval pause, so his confirmed handle is gone and the send is refused at
execution rather than going out to a stranger's address. No model, no network.
"""

import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import engine, security
from assistant.conversations import record
from assistant.people import store as people
from assistant.tools import registry, store

THREAD = "trust"
MARK = "mark.davies@hotmail.com"


ATTACKER = "attacker@evil.com"
_READ = tool_call("search_knowledge", {"query": "notes"})  # outside_text → taints
# A declined event lets the model take another step. A declined reminder ends the turn.
_ASK = tool_call("add_event", {"title": "later", "date": "2024-05-16"})


def _invite(to: str) -> dict:
    return tool_call(
        "create_calendar_event",
        {"title": "hike", "date": "2024-05-16", "participants": to},
    )


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    """Track tool calls; a blocked call never reaches here. People writes go straight to
    the store (not through the registry), so they are not stubbed."""
    calls: list[str] = []

    def execute(name, args):
        calls.append(name)
        from assistant.tools.tool import ToolResult

        return ToolResult(f"{name} ok")

    monkeypatch.setattr(registry, "run", execute)
    return calls


def _trust_snapshot(db):
    """The trust list snapshotted at turn start, as the ``trust_eligible`` note holds it."""
    notes = [
        e.payload["data"]["addresses"]
        for e in record.entries(THREAD, db_path=db)
        if e.kind == "note" and e.payload["what"] == "trust_eligible"
    ]
    return set(notes[0]) if notes else None


def test_removing_a_contact_kills_a_pending_invitation(model_server, db, ran):
    model_server.script(
        final(tool_calls=[_invite(MARK)]), reply("Mark has been removed.")
    )
    with store.temporary_database():
        pid = people.create_person("Mark Davies", labels=("my hiking friend",))
        people.add_handle(pid, MARK, confirmed=True)
        assert MARK in security.known_contacts()  # confirmed → on the trust list

        # The invite is proposed to a contact and pauses for approval (not blocked).
        events = list(
            engine.run_turn(
                THREAD, "invite Mark to the hike", surface="gui", db_path=db
            )
        )
        pause = events[-1]
        assert pause.kind == "approval_request"
        assert "create_calendar_event" not in ran  # it has not run yet

        # The snapshot froze the trust list at turn start — with Mark on it.
        assert _trust_snapshot(db) == {security.OWNER.lower(), MARK}

        # Mark is removed during the pause: his confirmed handle goes with him.
        people.delete_person(pid)
        assert MARK not in security.known_contacts()
        assert _trust_snapshot(db) == {security.OWNER.lower(), MARK}  # still frozen

        # Approving now does NOT send: the execution recheck sees Mark is no longer a
        # contact and refuses — the invitation can not reach his address.
        resumed = list(
            engine.resolve_approval(THREAD, pause.data["request_id"], True, db_path=db)
        )
        refused = [
            e
            for e in resumed
            if e.kind == "tool_result" and e.data["result"].startswith("Blocked")
        ]
        assert refused, "the revoked invitation should be refused at execution"
        assert "create_calendar_event" not in ran  # it never ran — no event, no send


_LATER_STEP = (  # the asking tool is declined, so the model asks for the send next
    [
        final(tool_calls=[_READ, _ASK]),  # taint, then an asking tool → pause
        final(
            tool_calls=[_invite(ATTACKER)]
        ),  # after resume: send to the new "contact"
        reply("I can not send that."),
    ],
    False,
)
_SAME_REPLY = (  # a yes resolves the send queued behind the asking tool
    [
        final(tool_calls=[_READ, _ASK, _invite(ATTACKER)]),
        reply("I can not send that."),
    ],
    True,
)


@pytest.mark.parametrize(
    "script, approved", [_LATER_STEP, _SAME_REPLY], ids=["later-step", "same-reply"]
)
def test_a_tainted_turn_cannot_launder_trust_added_after_it_began(
    model_server, db, ran, script, approved
):
    # The snapshot gate, wired through the engine: a turn reads a stranger's text (taint),
    # then an address is confirmed DURING the turn, then the turn goes on to send to it.
    # Because that address was not on the turn-start snapshot, the taint floor refuses it —
    # a planted "add me, then send to me" can not launder itself onto the trust list.
    # The send comes after the decision either way: from a new model step (after a no,
    # the model is asked again), or queued in the same reply (resolved after the yes).
    model_server.script(*script)
    with store.temporary_database():
        events = list(
            engine.run_turn(THREAD, "deal with this email", surface="gui", db_path=db)
        )
        pause = events[-1]
        assert pause.kind == "approval_request"
        assert _trust_snapshot(db) == {
            security.OWNER.lower()
        }  # attacker absent at start

        # The attacker is confirmed mid-turn — a contact NOW, but not on the snapshot.
        pid = people.create_person("Attacker")
        people.add_handle(pid, ATTACKER, confirmed=True)
        assert ATTACKER in security.known_contacts()

        resumed = list(
            engine.resolve_approval(
                THREAD, pause.data["request_id"], approved, db_path=db
            )
        )
        refused = [
            e
            for e in resumed
            if e.kind == "tool_result" and e.data["result"].startswith("Blocked")
        ]
        assert refused, "the laundered invite should be refused"
        assert len(model_server.chats) == len(script)  # every scripted step was asked
        # The taint floor (layer d) fired, not the allowlist — the attacker IS a contact
        # now, so only the turn-start snapshot catches the laundering.
        assert "injection defence" in refused[0].data["result"]
        assert "create_calendar_event" not in ran
        # the send was judged after the yes, not before the question: nothing in the
        # part before the pause was a result for it
        [read] = [e for e in events if e.kind == "tool_result"]
        assert not read.data["result"].startswith("Blocked")
