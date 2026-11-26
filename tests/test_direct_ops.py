"""C4: the direct-op tier — an explicit reminders read answered deterministically,
before the classifier, so it is never mislabelled into file search.

Deterministic: the direct-op path runs no model, so these touch only the DB.
"""

import pytest

from assistant.agent import tools
from assistant.respond import respond
from assistant.router import direct_ops


@pytest.mark.parametrize(
    "req,expected",
    [
        ("do I have any reminders", "list_reminders"),
        ("what are my reminders?", "list_reminders"),
        ("list my reminders", "list_reminders"),
        ("show me my reminders", "list_reminders"),
        ("check my reminders", "list_reminders"),
        (
            "remind me to call the dentist",
            None,
        ),  # a WRITE -> gated loop, not a direct op
        ("set a reminder for Friday", None),
        ("what's the capital of France?", None),
        ("how much is my copay?", None),
    ],
)
def test_match_reads_not_writes(req, expected):
    assert direct_ops.match(req) == expected


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(tools, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(tools, "_db_ready", False)


def test_respond_answers_reminders_without_the_model(isolated_db):
    tools.run_tool(
        "add_reminder", {"text": "Submit expense report", "date": "2024-05-16"}
    )
    events = list(respond("do I have any reminders", []))

    route = next(e for e in events if e.kind == "route")
    assert route.data["label"] == "direct_op"
    done = next(e for e in events if e.kind == "done")
    assert done.data["label"] == "direct_op"
    assert "Submit expense report" in done.text
    # no model ran: no streamed generation
    assert not any(e.kind == "delta" for e in events)
    assert [e.kind for e in events if e.kind == "tool_call"] == ["tool_call"]


def test_respond_empty_reminders_is_still_a_direct_answer(isolated_db):
    events = list(respond("do I have any reminders", []))
    done = next(e for e in events if e.kind == "done")
    assert done.data["label"] == "direct_op"
    assert "No reminders" in done.text


def test_a_reminder_write_does_not_take_the_direct_path(isolated_db, monkeypatch):
    # "remind me to…" must fall through to normal routing, not the direct read.
    assert direct_ops.match("remind me to buy milk tomorrow") is None
