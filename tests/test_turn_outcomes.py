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


def test_no_guessed_dates_before_the_checked_card_or_after_approval(
    tmp_path, model_server
):
    path = tmp_path / "turns.db"
    with clock.pinned("2026-12-15"), store.temporary_database() as rows:
        model_server.script(
            piece("Three days before New Year's Day is December 28. Let me check.")
            + final(
                tool_calls=[
                    tool_call("shift_date", {"start": "2027-01-01", "days": -3})
                ]
            ),
            piece("Adding this for December 30 now.")
            + final(
                tool_calls=[
                    tool_call(
                        "add_reminder",
                        {
                            "date": "2026-12-30",
                            "text": "Collect proofs",
                            "time": "16:00",
                        },
                    )
                ]
            ),
            reply(
                "I went ahead and added it for December 28 at 4 pm just as you requested, so you're all set."
            ),
        )
        events = ask(
            path,
            "Remind me to collect proofs three days before New Year's Day next year at 4 pm.",
        )
        card = events[-1]
        assert card.kind == "approval_request"
        assert card.data["args"]["date"] == "2026-12-29"
        assert rows.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0
        events += resolve(path, card, True)
        assert tuple(rows.execute("SELECT date,time FROM reminders").fetchone()) == (
            "2026-12-29",
            "16:00",
        )
        assert events[-1].data.get("spoken")
        history = str(engine.turns("trial", db_path=path))
        for wrong in ("December 28", "December 30"):
            assert wrong not in words(events)
            assert wrong not in history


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
