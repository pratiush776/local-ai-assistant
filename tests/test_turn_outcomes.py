"""Review card decisions and reminder offsets should have one consistent account."""

import pytest
from fake_model_server import final, piece, reply, tool_call

from assistant import clock
from assistant.agent import engine
from assistant.conversations import record
from assistant.tools import store


def ask(path, text):
    return list(engine.run_turn("trial", text, surface="gui", db_path=path))


def resolve(path, card, approve):
    assert card.kind == "approval_request"
    return list(
        engine.resolve_approval("trial", card.data["request_id"], approve, db_path=path)
    )


def words(events):
    return "".join(e.text for e in events if e.kind == "delta")


@pytest.mark.parametrize(
    ("name", "args", "expected"),
    [
        (
            "draft_email",
            {"to": "sam@example.org", "subject": "Lab", "body": "New copy."},
            "I didn't save that draft.",
        ),
        (
            "update_draft",
            {"draft_id": 1, "body": "New copy."},
            "I didn't change that draft.",
        ),
        ("delete_draft", {"draft_id": 1}, "I didn't delete that draft."),
    ],
)
def test_declined_draft_uses_recorded_decision_even_after_reopen(
    name, args, expected, tmp_path, model_server
):
    path = tmp_path / "turns.db"
    with store.temporary_database() as rows:
        rows.execute(
            "INSERT INTO drafts(recipient, subject, body, changed) VALUES ('sam@example.org', 'Lab', 'Original.', '2026-12-14')"
        )
        model_server.script(
            final(tool_calls=[tool_call(name, args)]),
            reply("The draft is saved and ready."),
        )
        card = ask(path, "Please help with my draft.")[-1]
        assert engine.pending_approval("trial", db_path=path)
        events = resolve(path, card, False)
        assert words(events) == events[-1].text == expected
        assert [r["body"] for r in rows.execute("SELECT body FROM drafts")] == [
            "Original."
        ]
        assert len(model_server.chats) == 1
        assert not engine.pending_approval("trial", db_path=path)
        assert [
            m.content
            for m in record.messages("trial", db_path=path)
            if m.role == "assistant" and m.content
        ] == [expected]


def test_a_standalone_date_question_can_still_explain_the_math(tmp_path, model_server):
    model_server.script(
        piece("I'll check that date.")
        + final(
            tool_calls=[tool_call("shift_date", {"start": "2027-01-01", "days": -3})]
        ),
        reply("December 29."),
    )
    with store.temporary_database():
        events = ask(
            tmp_path / "turns.db", "Which day is three days before January 1 2027?"
        )
        assert "I'll check that date." in words(events)
        assert "December 29" in words(events)


def test_offset_receipt_still_leaves_room_for_a_second_task(tmp_path, model_server):
    path = tmp_path / "turns.db"
    with clock.pinned("2026-12-15"), store.temporary_database():
        model_server.script(
            final(
                tool_calls=[
                    tool_call(
                        "add_reminder", {"date": "2026-12-23", "text": "Collect proofs"}
                    )
                ]
            ),
            final(tool_calls=[tool_call("list_reminders", {})]),
            reply("Here is the list."),
        )
        card = ask(
            path,
            "Two days before Christmas this year, remind me to collect proofs and then show my reminders.",
        )[-1]
        events = resolve(path, card, True)
        assert [e.text for e in events if e.kind == "tool_call"].count(
            "list_reminders"
        ) == 1
