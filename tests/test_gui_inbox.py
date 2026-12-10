"""The window's Inbox tab (gui/inbox_panel.py): its handlers, run as Gradio runs them,
against a scratch database, stubbed tools and the scripted model server."""

import threading
from types import SimpleNamespace

import pytest
from fake_model_server import reply

from assistant import surface
from assistant.agent import engine
from assistant.conversations import people_harvest, record
from assistant.conversations import store as convstore
from assistant.gui import app, chat, inbox_panel
from assistant.people import store as people
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

NOTE = "Mark <script>alert(1)</script> is leading the hike"
EVIDENCE = "Mark is leading the hike on Saturday"


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def mark():
    """Mark's id, a curated person in a scratch People store: the write an ask waits on
    is checked against him, and its card names him."""
    with store.temporary_database():
        yield people.create_person("Mark")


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


def ask(db, person_id, evidence=EVIDENCE) -> str:
    """A People harvest ask's job thread, opened the way the harvest opens one, waiting
    on its update_person."""
    return people_harvest._open_ask_thread(
        "src-1",
        "Mark",
        NOTE,
        person_id,
        evidence=evidence,
        tainted=False,
        db_path=db,
    )


def read_then_write(db) -> str:
    """A job thread whose first step reads an email (a stranger's text), then waits on
    the add_reminder it proposes."""
    thread_id = convstore.create_thread(
        title="Reminder: Hiking with Mark", job_id="a-job", db_path=db
    )
    for _ in engine.run_turn(
        thread_id,
        "Read the email, then propose a reminder.",
        surface="job:a-job",
        settings=engine.Settings(tools=(), lane="background"),
        requests=[
            {"name": "read_email", "arguments": {"number": 1}},
            {
                "name": "add_reminder",
                "arguments": {"text": "Hiking with Mark", "date": "2024-05-18"},
            },
        ],
        db_path=db,
    ):
        pass
    return thread_id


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


def test_load_lists_the_job_threads_and_shows_the_selected_one(db, panel, mark):
    thread_id = ask(db, mark)

    nothing = unpack(inbox_panel.load_inbox())
    shown = unpack(inbox_panel.load_inbox(thread_id))

    [(label, value)] = nothing.choices
    assert value == thread_id
    assert label.startswith("A note about Mark · ")
    assert label.endswith(" · needs your decision")
    assert (nothing.value, nothing.detail_shown, nothing.actions_shown) == (
        None,
        False,
        False,
    )
    assert not nothing.open_shown
    assert shown.value == thread_id
    assert shown.detail_shown and shown.actions_shown and shown.open_shown
    # where the fact came from, then the approval card, its text escaped
    assert f"From your conversation: “{EVIDENCE}”" in shown.detail
    assert "<script>" not in shown.detail
    assert "Mark &lt;script&gt;alert(1)&lt;/script&gt; is leading the hike" in (
        shown.detail
    )
    assert "Approval needed" in shown.detail
    assert "Change Mark in People?" in shown.detail  # the question in its own words
    assert inbox_panel.TAINTED not in shown.detail  # nothing was read before it


def test_a_write_after_a_strangers_text_carries_the_banner(db, panel):
    thread_id = read_then_write(db)

    shown = unpack(inbox_panel.load_inbox(thread_id))

    assert "Add this reminder?\n  Reminder: Hiking with Mark" in shown.detail
    assert inbox_panel.TAINTED in shown.detail
    assert "From your conversation" not in shown.detail  # no origin note


def test_the_evidence_phrase_is_shown_escaped(db, panel, mark):
    thread_id = ask(db, mark, evidence="<img src=x onerror=alert(1)> Mark leads")

    shown = unpack(inbox_panel.load_inbox(thread_id))

    assert "<img" not in shown.detail
    assert "&lt;img src=x onerror=alert(1)&gt; Mark leads" in shown.detail


def test_approve_runs_the_write_and_shows_what_came_of_it(
    model_server, db, panel, mark
):
    thread_id = ask(db, mark)
    model_server.script(reply("I added the note."))

    after = unpack(inbox_panel.approve(thread_id))

    assert "Approved: update_person ran. update_person ok" in after.status
    assert after.status_shown and not after.actions_shown
    assert [name for name, _ in panel.calls] == ["update_person"]
    ended(db, thread_id, panel)
    [(label, _)] = unpack(inbox_panel.load_inbox(thread_id)).choices
    assert label.endswith(" · done")
    # deciding again finds nothing waiting, and runs nothing
    again = unpack(inbox_panel.approve(thread_id))
    assert "Nothing is waiting" in again.status
    assert [name for name, _ in panel.calls].count("update_person") == 1


def test_deny_runs_nothing_and_says_so(model_server, db, panel, mark):
    thread_id = ask(db, mark)
    model_server.script(reply("I left it."))

    after = unpack(inbox_panel.deny(thread_id))

    assert "Declined: update_person was not run." in after.status
    assert "update_person" not in [name for name, _ in panel.calls]
    ended(db, thread_id, panel)
    [(label, _)] = unpack(inbox_panel.load_inbox(thread_id)).choices
    assert label.endswith(" · declined")


def test_an_approved_write_with_no_result_says_so(db, panel, mark):
    thread_id = ask(db, mark)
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
    assert not {
        "_schedule_demo_job",
        "_run_pending_recovery",
        "inbox_demo",
        "_run_scan",
        "_scan_now",
        "inbox_scan",
    } & set(vars(app))


def test_running_the_brief_now_leaves_the_daily_schedule_in_place(monkeypatch):
    added = []
    monkeypatch.setattr(
        app._scheduler, "add_job", lambda *a, **k: added.append(k["id"])
    )
    app._run_brief_now()
    assert added == ["morning-brief-now"]
