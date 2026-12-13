"""A reminder's notes: the `note` column added to a reminders table made before it, the
tools adding and changing a reminder with a note (an empty one removes it), the
questions before them showing it, `list_reminders` giving it under its reminder as
`list_events` gives an event's (and the details of a list shown in a chat turn), the
row on the page carrying it, and an edit by hand writing it.

No model server, no network; every test on a database of its own. The suite pins today
to 2024-05-15 (a Wednesday).
"""

import sqlite3

import pytest

from assistant import reminders_view
from assistant.app_view import BadRequest
from assistant.tools import registry, store
from assistant.tools import reminders as tool
from assistant.tools.tool import in_turn

PROVIDER = reminders_view.PROVIDER


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """The tools' tables in this test's own database."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tools.db")
    monkeypatch.setattr(store, "_db_ready", False)


def note_of(rid) -> str | None:
    with store.connect() as conn:
        return conn.execute(
            "SELECT note FROM reminders WHERE id=?", (int(rid),)
        ).fetchone()[0]


def test_a_reminders_table_made_before_notes_gains_the_column(tmp_path):
    with sqlite3.connect(store.DB_PATH) as conn:
        conn.execute(
            "CREATE TABLE reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, "
            "date TEXT, time TEXT, done INTEGER DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO reminders (text,date) VALUES ('Call the bank','2024-05-15')"
        )

    store.ensure_ready()

    with store.connect() as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(reminders)")}
        kept = conn.execute("SELECT text, note FROM reminders").fetchall()
    assert "note" in columns
    assert [tuple(row) for row in kept] == [("Call the bank", None)]  # none: empty


def test_add_reminder_keeps_a_note_and_its_question_shows_it():
    args = {
        "text": "Call the bank",
        "date": "2024-05-16",
        "note": "  Ask for the PIN. ",
    }

    card = tool._card_add(args)
    added = registry.run("add_reminder", args)

    assert [(row.label, row.value) for row in card.rows] == [
        ("Reminder", "Call the bank"),
        ("When", "Thursday, May 16"),
        ("Notes", "Ask for the PIN."),
    ]
    [ref] = added.data["changed"]
    assert note_of(ref.id) == "Ask for the PIN."
    # with none, or an empty one, the question has no Notes row and none is kept
    plain = {"text": "Pay rent", "date": "2024-05-16", "note": " "}
    assert [row.label for row in tool._card_add(plain).rows] == ["Reminder", "When"]
    [ref] = registry.run("add_reminder", plain).data["changed"]
    assert note_of(ref.id) is None


def test_update_reminder_changes_and_removes_a_note():
    [ref] = registry.run(
        "add_reminder", {"text": "Call the bank", "date": "2024-05-16"}
    ).data["changed"]

    card = tool._card_update({"reminder_id": ref.id, "note": "Ask for the PIN."})
    assert (card.rows[-1].label, card.rows[-1].value, card.rows[-1].was) == (
        "Notes",
        "Ask for the PIN.",
        None,
    )
    changed = registry.run(
        "update_reminder", {"reminder_id": ref.id, "note": "Ask for the PIN."}
    )
    assert str(changed) == (
        f"Reminder #{ref.id} changed (note changed). It is now 2024-05-16 (Thursday): "
        "Call the bank"
    )
    assert note_of(ref.id) == "Ask for the PIN."

    card = tool._card_update({"reminder_id": ref.id, "note": ""})
    assert (card.rows[-1].label, card.rows[-1].value, card.rows[-1].was) == (
        "Notes",
        "",
        "Ask for the PIN.",
    )
    registry.run("update_reminder", {"reminder_id": ref.id, "note": ""})
    assert note_of(ref.id) is None
    again = registry.run("update_reminder", {"reminder_id": ref.id, "note": ""})
    assert again.failed  # it reads that way already


def test_list_reminders_gives_a_note_under_its_reminder_as_list_events_does():
    registry.run(
        "add_reminder",
        {"text": "Call the bank", "date": "2024-05-15", "note": "Ask for the PIN."},
    )
    registry.run("add_reminder", {"text": "Pay rent", "date": "2024-05-15"})

    listed = str(registry.run("list_reminders", {"date": "2024-05-15"}))

    assert listed.splitlines()[:3] == [
        "#1 · 2024-05-15 (Wednesday) · Call the bank",
        "    note: Ask for the PIN.",
        "#2 · 2024-05-15 (Wednesday) · Pay rent",
    ]
    with in_turn("thread-1", "turn-1"):
        shown = registry.run("list_reminders", {"date": "2024-05-15"})
    # what the model is told is a count, as before; the details carry the note
    assert "PIN" not in str(shown)
    assert shown.data["details"] == (
        "1. Call the bank | Wednesday, May 15\n"
        "   note: Ask for the PIN.\n"
        "2. Pay rent | Wednesday, May 15"
    )


def test_the_row_carries_its_note_and_its_line_for_the_model_is_as_it_was():
    [ref] = registry.run(
        "add_reminder",
        {"text": "Call the bank", "date": "2024-05-16", "note": "Ask for the PIN."},
    ).data["changed"]

    item = PROVIDER.get([ref.id])[ref.id]

    assert item.fields["note"] == "Ask for the PIN."
    assert item.line == "Call the bank | Thursday, May 16"


def test_an_edit_by_hand_writes_a_note_clears_it_and_leaves_it_when_not_given():
    [ref] = registry.run(
        "add_reminder", {"text": "Call the bank", "date": "2024-05-16"}
    ).data["changed"]
    three = {"text": "Call the bank", "date": "2024-05-16", "time": ""}

    PROVIDER.act(ref.id, "edit", fields={**three, "note": " Ask for the PIN. "})
    assert note_of(ref.id) == "Ask for the PIN."

    PROVIDER.act(ref.id, "edit", fields={**three, "text": "Call the bank today"})
    assert note_of(ref.id) == "Ask for the PIN."  # left out: as it was

    with pytest.raises(BadRequest) as unchanged:
        PROVIDER.act(
            ref.id,
            "edit",
            fields={**three, "text": "Call the bank today", "note": "Ask for the PIN."},
        )
    assert unchanged.value.args == ("unchanged",)

    PROVIDER.act(ref.id, "edit", fields={**three, "note": ""})
    assert note_of(ref.id) is None

    with pytest.raises(BadRequest) as refused:
        PROVIDER.act(ref.id, "edit", fields={**three, "note": None})
    assert refused.value.args == ("fields",)
