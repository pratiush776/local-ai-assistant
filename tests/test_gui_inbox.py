"""The window's Inbox tab (gui/inbox_panel.py): its handlers, run as Gradio runs them,
against a scratch database, stubbed tools and the scripted model server."""

import threading
from types import SimpleNamespace

import pytest
from fake_model_server import reply

from assistant import surface
from assistant.agent import engine
from assistant.conversations import record
from assistant.gui import app, chat, inbox_panel
from assistant.jobs import suggest
from assistant.tools import registry
from assistant.tools.tool import ToolResult

EMAIL = {
    "id": "7",
    "subject": "Hike <script>alert(1)</script>",
    "body": "Sat 18th at 8",
    "sender": "mark@example.org",
    "read": False,
    "timestamp": "2024-05-15T08:00:00",
}
HIKE = suggest.Proposal(what="Hiking with Mark", when="2024-05-18", evidence="Sat 18th")


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def panel(db, monkeypatch):
    """The panel on a scratch database, tools stubbed (`calls` lists what ran), and the
    threads `surface` starts kept so the test can wait for them."""
    state = SimpleNamespace(calls=[], threads=[])
    monkeypatch.setattr(inbox_panel, "DB_PATH", db)

    def execute(name, args):
        state.calls.append((name, args))
        return ToolResult(f"{name} ok")

    def tracked(target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        state.threads.append(thread)

    monkeypatch.setattr(registry, "run", execute)
    monkeypatch.setattr(surface, "_in_background", tracked)
    yield state
    for thread in state.threads:
        thread.join(5)


def suggestion(db) -> str:
    return suggest._propose(EMAIL, HIKE, db)


def unpack(updates):
    listing, detail, actions, open_button, status = updates
    return SimpleNamespace(
        choices=listing["choices"],
        value=listing["value"],
        detail=detail["value"],
        detail_shown=detail["visible"],
        actions_shown=actions["visible"],
        open_shown=open_button["visible"],
        status=status["value"],
        status_shown=status["visible"],
    )


def ended(db, thread_id, panel):
    for thread in panel.threads:
        thread.join(5)
    last = record.entries(thread_id, db_path=db)[-1]
    assert (last.kind, last.payload["what"]) == ("note", "cleared")


def test_load_lists_the_job_threads_and_shows_the_selected_one(db, panel):
    thread_id = suggestion(db)

    nothing = unpack(inbox_panel.load_inbox())
    shown = unpack(inbox_panel.load_inbox(thread_id))

    [(label, value)] = nothing.choices
    assert value == thread_id
    assert label.startswith("Reminder: Hiking with Mark · ")
    assert label.endswith(" · needs your decision")
    assert (nothing.value, nothing.detail_shown, nothing.actions_shown) == (
        None,
        False,
        False,
    )
    assert not nothing.open_shown
    assert shown.value == thread_id
    assert shown.detail_shown and shown.actions_shown and shown.open_shown
    # the stranger's words are shown escaped, with the approval card and its banner
    assert "<script>" not in shown.detail
    assert "Hike &lt;script&gt;alert(1)&lt;/script&gt;" in shown.detail
    assert "Sat 18th" in shown.detail
    assert "Approval needed" in shown.detail
    assert "add_reminder" in shown.detail
    assert inbox_panel.TAINTED in shown.detail


def test_the_evidence_phrase_is_shown_escaped(db, panel):
    marked = suggest.Proposal(
        what="Hiking",
        when="2024-05-18",
        evidence="<img src=x onerror=alert(1)> Sat 18th",
    )
    thread_id = suggest._propose(EMAIL, marked, db)

    shown = unpack(inbox_panel.load_inbox(thread_id))

    assert "<img" not in shown.detail
    assert "&lt;img src=x onerror=alert(1)&gt; Sat 18th" in shown.detail


def test_approve_runs_the_write_and_shows_what_came_of_it(model_server, db, panel):
    thread_id = suggestion(db)
    model_server.script(reply("I added the reminder."))

    after = unpack(inbox_panel.approve(thread_id))

    assert "Approved: add_reminder ran. add_reminder ok" in after.status
    assert after.status_shown and not after.actions_shown
    assert [name for name, _ in panel.calls] == ["get_email", "add_reminder"]
    ended(db, thread_id, panel)
    [(label, _)] = unpack(inbox_panel.load_inbox(thread_id)).choices
    assert label.endswith(" · done")
    # deciding again finds nothing waiting, and runs nothing
    again = unpack(inbox_panel.approve(thread_id))
    assert "Nothing is waiting" in again.status
    assert [name for name, _ in panel.calls].count("add_reminder") == 1


def test_deny_runs_nothing_and_says_so(model_server, db, panel):
    thread_id = suggestion(db)
    model_server.script(reply("I left it."))

    after = unpack(inbox_panel.deny(thread_id))

    assert "Declined: add_reminder was not run." in after.status
    assert "add_reminder" not in [name for name, _ in panel.calls]
    ended(db, thread_id, panel)
    [(label, _)] = unpack(inbox_panel.load_inbox(thread_id)).choices
    assert label.endswith(" · declined")


def test_an_approved_write_with_no_result_says_so(db, panel):
    thread_id = suggestion(db)
    request_id = engine.pending_approval(thread_id, db_path=db)["request_id"]
    record.append_note(
        thread_id,
        request_id.split(":")[0],
        "approval_granted",
        {"request_id": request_id},
        db_path=db,
    )

    [(label, _)] = unpack(inbox_panel.load_inbox()).choices

    assert label.endswith(" · approved, result unknown")


def wired(component, event):
    return [
        fn.fn
        for fn in app.demo.fns.values()
        if (component._id, event) in [tuple(t) for t in fn.targets]
    ]


def test_the_inbox_tab_is_wired_to_the_panel_and_the_chat():
    assert wired(app.inbox_approve, "click") == [inbox_panel.approve]
    assert wired(app.inbox_deny, "click") == [inbox_panel.deny]
    assert wired(app.inbox_open, "click")[0] is chat.resume_chat
    assert wired(app.inbox_brief_now, "click") == [app._run_brief_now]
    assert not {"_schedule_demo_job", "_run_pending_recovery", "inbox_demo"} & set(
        vars(app)
    )


def test_running_the_brief_now_leaves_the_daily_schedule_in_place(monkeypatch):
    added = []
    monkeypatch.setattr(
        app._scheduler, "add_job", lambda *a, **k: added.append(k["id"])
    )
    app._run_brief_now()
    assert added == ["morning-brief-now"]
