"""C2: delete_reminder — id-targeted, approval-gated, with a legible approval preview.

Reminders are an exact/record source: a delete targets one row by id (never a fuzzy
match), an unknown id fails loudly instead of silently succeeding, and the approval
resolves the id to its 'date: text' so the person sees what they are removing.
"""

import pytest
from fake_model_server import final, tool_call

from assistant import surface
from assistant.agent import engine, tools
from assistant.mcp import client as mcp_client


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(tools, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(tools, "_db_ready", False)


def test_list_reminders_surfaces_the_id(isolated_db):
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    assert tools.run_tool("list_reminders", {}) == "#1 · 2024-05-20: Pay rent"


def test_delete_removes_exactly_that_row_and_echoes_it(isolated_db):
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    tools.run_tool("add_reminder", {"text": "Call Sam", "date": "2024-05-22"})

    echo = tools.run_tool("delete_reminder", {"reminder_id": 1})
    assert echo == "Deleted reminder #1 (2024-05-20: Pay rent)."

    remaining = tools.run_tool("list_reminders", {})
    assert "Pay rent" not in remaining
    assert remaining == "#2 · 2024-05-22: Call Sam"  # the other row is untouched


def test_unknown_id_fails_loudly_and_changes_nothing(isolated_db):
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    out = tools.run_tool("delete_reminder", {"reminder_id": 99})
    assert "No reminder with id 99" in out
    assert tools.run_tool("list_reminders", {}) == "#1 · 2024-05-20: Pay rent"


def test_string_id_is_coerced(isolated_db):
    # qwen sometimes passes a stringified number; it must still resolve to the row.
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    assert "Deleted reminder #1" in tools.run_tool(
        "delete_reminder", {"reminder_id": "1"}
    )


def test_delete_reminder_requires_approval():
    assert mcp_client.needs_approval("delete_reminder") is True


def test_approval_preview_resolves_only_for_delete(isolated_db):
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    assert (
        tools.approval_preview("delete_reminder", {"reminder_id": 1})
        == "2024-05-20: Pay rent"
    )
    assert tools.approval_preview("delete_reminder", {"reminder_id": 99}) is None
    assert (
        tools.approval_preview("add_reminder", {"text": "x", "date": "2024-05-20"})
        is None
    )


def test_format_approval_shows_target_without_dropping_args():
    out = surface.format_approval(
        "delete_reminder", {"reminder_id": 1}, preview="2024-05-20: Pay rent"
    )
    assert "reminder_id: 1" in out  # the real authorized arg, shown verbatim
    assert "target: 2024-05-20: Pay rent" in out  # the legible resolve, alongside


def test_the_turn_waits_on_a_delete_with_the_reminder_it_names(
    isolated_db, model_server, tmp_path
):
    tools.run_tool("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"reminder_id": 1})])
    )

    events = list(
        engine.run_turn(
            "t-delete",
            "delete my rent reminder",
            surface="gui",
            db_path=tmp_path / "app.db",
        )
    )

    pause = events[-1]
    assert (pause.kind, pause.text) == ("approval_request", "delete_reminder")
    assert pause.data["preview"] == "2024-05-20: Pay rent"
    # the card names the reminder and keeps the real argument beside it
    card = surface.format_approval(
        pause.text, pause.data["args"], preview=pause.data["preview"]
    )
    assert "reminder_id: 1" in card and "target: 2024-05-20: Pay rent" in card
    # the turn waits BEFORE the delete runs, so the row is still there until approved
    assert "Pay rent" in tools.run_tool("list_reminders", {})
