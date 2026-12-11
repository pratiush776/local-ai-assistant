"""An agent task runs on a disposable, seeded database and leaves the caller's untouched.

The model is scripted (the `model_server` fixture) and the real tools run, through the
turn loop the app runs (`agent_eval.drive`)."""

from fake_model_server import final, reply, tool_call

from assistant.evals import agent_eval
from assistant.tools import registry, store


def test_agent_eval_seeds_and_scores_disposable_state(
    tmp_path, monkeypatch, model_server
):
    app_db = tmp_path / "assistant.db"
    calendar = tmp_path / "calendar.json"
    calendar.write_text(
        '{"events": [{"id": "dentist", "title": "Dentist appointment", '
        '"start": "2024-05-18T09:00", "end": "2024-05-18T10:00"}]}'
    )
    monkeypatch.setattr(store, "DB_PATH", app_db)
    monkeypatch.setattr(store, "CALENDAR_SEED", calendar)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.setattr(agent_eval, "capture", lambda *_: None)

    registry.run("add_reminder", {"text": "Keep me", "date": "2024-05-21"})
    original = app_db.read_bytes()

    # each run: look at the calendar and the reminders, then write one (after the yes
    # the model is asked once more; its reply, asking for no tool, is dropped)
    one_run = (
        final(
            tool_calls=[
                tool_call("list_events", {"date": "2024-05-18"}),
                tool_call("list_reminders", {}),
            ]
        ),
        final(
            tool_calls=[
                tool_call("add_reminder", {"text": "Buy milk", "date": "2024-05-16"})
            ]
        ),
        reply("Added."),
    )
    model_server.script(*one_run, *one_run)
    seen: list[list] = []

    def recording(text: str) -> list:
        events = agent_eval.drive(text)
        seen.append(events)
        return events

    task = {"id": "OWN2", "task": "Remind me to buy milk", "kind": "write"}
    task["check"] = "check_milk_reminder"
    assert agent_eval.run_task(task, recording)["passed"]
    assert agent_eval.run_task(task, recording)["passed"]

    for events in seen:
        results = {e.text: e.data["result"] for e in events if e.kind == "tool_result"}
        # a turn's list tools answer with a count, not the rows: the one seeded event
        # and the one seed reminder, not the caller's reminder and not the milk
        # reminder an earlier run wrote (either would make it 2 reminders)
        assert "showing 1 event (on Saturday, May 18)" in results["list_events"]
        assert "showing 1 reminder (not done)" in results["list_reminders"]
        assert results["add_reminder"].startswith('Added "Buy milk"')
    assert app_db.read_bytes() == original
    assert registry.run("list_reminders", {}) == "#1 · 2024-05-21 (Tuesday) · Keep me"
