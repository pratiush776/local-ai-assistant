"""Pending approvals use the very draft or reminder on the card, across restarts."""

import sqlite3
from contextlib import closing, nullcontext

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.conversations import record
from assistant.tools import approval_guard, mail, store

DRAFT = {"draft_id": 1}
REMINDER = {"reminder_id": 1}


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "assistant.db"
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", clock.MORNING)
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO drafts(recipient, subject, body, reply_to, changed) "
            "VALUES ('alex@example.org','Trip','Original','thread-a','2024-05-14')"
        )
        conn.executemany(
            "INSERT INTO reminders(text,date,note) VALUES (?, '2024-05-15',?)",
            [("Call Mom", "Before noon"), ("Pick up keys", None)],
        )
    return path


def ask(db, model_server, name, args, *, screen=None, rest=()):
    model_server.script(
        final(tool_calls=[tool_call(name, args), *rest]),
        reply("Done."),
    )
    pause = list(
        engine.run_turn(
            "t", "Please go ahead.", surface="gui", screen=screen, db_path=db
        )
    )[-1]
    assert (pause.kind, pause.text) == ("approval_request", name)
    assert "target_version" not in str(pause.data)
    assert "target_version" not in str(engine.turns("t", db_path=db))
    assert "approval_version" not in str(pause.data)
    return pause.data["request_id"]


def approve(db, request_id):
    return list(engine.resolve_approval("t", request_id, True, db_path=db))


@pytest.mark.parametrize("queued", [False, True])
def test_stop_before_approved_dispatch_skips_the_write_and_rest(
    db, model_server, queued
):
    rest = [tool_call("delete_draft", DRAFT)] if queued else []
    request = ask(db, model_server, "delete_reminder", REMINDER, rest=rest)
    before = state(db)
    events = engine.resolve_approval("t", request, True, db_path=db)
    first = next(events)
    assert (first.kind, first.text) == ("tool_call", "delete_reminder")
    assert engine.cancel("t")
    tail = list(events)
    assert state(db) == before
    assert (tail[-1].kind, tail[-1].data["stopped"]) == ("done", "cancelled")
    assert "spoken" not in tail[-1].data
    assert not any(e.kind in ("approval_request", "changed") for e in tail)
    assert sum(e.kind == "tool_call" for e in tail) == len(rest)
    results = [e.data for e in tail if e.kind == "tool_result"]
    assert len(results) == 1 + len(rest)
    assert all(not r["ok"] and r["ms"] is None for r in results)
    assert not record.unanswered_requests("t", db_path=db)
    with pytest.raises(engine.ApprovalError):
        approve(db, request)
    assert len(model_server.chats) == 1


def state(db):
    with closing(sqlite3.connect(db)) as conn:
        return [
            conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            for table in ("drafts", "reminders")
        ]


def stale(db, request_id, model_server):
    # Simulate a restart with fresh connections. The card must stay as originally shown.
    store.init_db()
    pending = engine.pending_approval("t", db_path=db)
    assert pending["request_id"] == request_id
    assert "target_version" not in str(pending)
    before = state(db)
    events = approve(db, request_id)
    assert before == state(db)
    assert events[-1].kind == "done"
    if pending["decision"]["kind"] == "reminder":
        assert events[-1].text.count("?") == 1
        assert "title and date" in events[-1].text
    else:
        assert "Check Drafts" in events[-1].text
    assert not any(e.kind in ("approval_request", "changed") for e in events)
    assert not engine.pending_approval("t", db_path=db)
    assert not record.unanswered_requests("t", db_path=db)
    assert len(model_server.chats) == 1


@pytest.mark.parametrize(
    ("name", "args", "change"),
    [
        ("update_draft", dict(DRAFT, body="Shorter"), "UPDATE drafts SET body='New'"),
        ("delete_draft", DRAFT, "UPDATE drafts SET reply_to='thread-b'"),
        ("delete_draft", DRAFT, "UPDATE drafts SET send_attempt='pending'"),
        ("delete_draft", DRAFT, "DELETE FROM drafts"),
        (
            "update_reminder",
            dict(REMINDER, done=True),
            "UPDATE reminders SET note='New'",
        ),
        ("delete_reminder", REMINDER, "UPDATE reminders SET done=1"),
        ("delete_reminder", REMINDER, "DELETE FROM reminders"),
        (
            "delete_reminder",
            REMINDER,
            (
                "INSERT OR REPLACE INTO reminders "
                "(id,text,date,note) VALUES (1,'Call Mom','2024-05-15','Before noon')"
            ),
        ),
        (
            "delete_draft",
            DRAFT,
            "UPDATE drafts SET body='New'; UPDATE drafts SET body='Original'",
        ),
    ],
)
def test_another_window_changed_the_target(db, model_server, name, args, change):
    request = ask(
        db,
        model_server,
        name,
        args,
        rest=[tool_call("add_reminder", {"text": "Second", "date": "2024-05-16"})],
    )
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(change)
    stale(db, request, model_server)


def test_the_list_number_wins_over_id_and_the_selected_row_must_still_match(
    db, model_server
):
    screen = snapshot.Snapshot(
        snapshot.new_id(),
        "screen",
        None,
        "reminders",
        What("today", None, "today"),
        ((Ref("reminder", "reminder-2"), 1), (Ref("reminder", "reminder-1"), 2)),
        None,
    )
    request = ask(
        db, model_server, "delete_reminder", dict(REMINDER, number=1), screen=screen
    )
    with store.connect() as conn:
        conn.execute("UPDATE reminders SET text='Updated' WHERE id=2")
    stale(db, request, model_server)


def test_the_reply_conversation_cannot_change_after_preview(
    db, model_server, monkeypatch
):
    monkeypatch.setattr(mail, "_reply_link", lambda *a: "thread-a")
    request = ask(
        db,
        model_server,
        "draft_email",
        {"to": "alex@example.org", "subject": "Plan", "body": "Hello"},
    )
    monkeypatch.setattr(mail, "_reply_link", lambda *a: "thread-b")
    stale(db, request, model_server)


def test_a_different_row_and_job_bookkeeping_do_not_invalidate_a_card(db, model_server):
    request = ask(db, model_server, "update_draft", dict(DRAFT, body="Shorter"))
    with store.connect() as conn:
        conn.execute("UPDATE drafts SET asked=1")
        conn.execute("UPDATE reminders SET note='Changed'")
    store.init_db()
    approve(db, request)
    assert mail.drafts()[0]["body"] == "Shorter"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("delete_draft", DRAFT),
        ("update_draft", dict(DRAFT, subject="Weekend")),
        ("delete_reminder", REMINDER),
        ("update_reminder", dict(REMINDER, time="18:00")),
    ],
)
def test_edit_after_version_check_is_still_protected_in_sql(
    db, model_server, monkeypatch, name, args
):
    request = ask(db, model_server, name, args)
    bind = approval_guard.bind
    concurrent = []

    def interleave(*args):
        bind(*args)
        # After validation and the final read, before the actual DELETE or UPDATE.
        with store.connect() as conn:
            if name.endswith("draft"):
                conn.execute("UPDATE drafts SET body='Other window' WHERE id=1")
            else:
                conn.execute("UPDATE reminders SET note='Other window' WHERE id=1")
        concurrent.append(state(db))

    monkeypatch.setattr(approval_guard, "bind", interleave)
    events = approve(db, request)
    assert concurrent == [state(db)]
    assert events[-1].kind == "done" and "couldn't verify" in events[-1].text
    assert len(model_server.chats) == 1


@pytest.mark.parametrize(
    "name,args", [("delete_draft", DRAFT), ("delete_reminder", REMINDER)]
)
def test_an_old_card_with_no_stored_version_fails_closed(
    db, model_server, monkeypatch, name, args
):
    monkeypatch.setattr(approval_guard, "preview", lambda: nullcontext({}))
    request = ask(db, model_server, name, args)
    stale(db, request, model_server)


def test_an_updated_subject_cannot_silently_change_the_reply_thread(
    db, model_server, monkeypatch
):
    monkeypatch.setattr(mail, "_kept_link", lambda *a: "thread-a")
    request = ask(db, model_server, "update_draft", dict(DRAFT, subject="Re: Trip"))
    monkeypatch.setattr(mail, "_kept_link", lambda *a: None)
    stale(db, request, model_server)


def test_a_second_card_on_the_same_item_is_invalid_after_the_first_is_approved(
    db, model_server
):
    request = ask(db, model_server, "delete_draft", DRAFT)
    # Another chat has already approved an edit to this same draft.
    with approval_guard.preview() as fields:
        mail._card_update({"draft_id": 1, "body": "New version"})
    result = approval_guard.run(
        "update_draft", {"draft_id": 1, "body": "New version"}, fields["target_version"]
    )
    assert not result.failed
    assert mail.drafts()[0]["body"] == "New version"
    stale(db, request, model_server)


def test_ordinary_new_draft_still_saves_after_restart(db, model_server):
    request = ask(
        db,
        model_server,
        "draft_email",
        {"to": "sam@example.org", "subject": "Brunch", "body": "At nine?"},
    )
    store.init_db()
    approve(db, request)
    [saved] = [d for d in mail.drafts() if d["recipient"] == "sam@example.org"]
    assert (saved["subject"], saved["body"], saved["reply_to"]) == (
        "Brunch",
        "At nine?",
        None,
    )


def test_migration_preserves_a_revision_but_copying_a_row_cannot_reuse_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "older.db")
    with store.connect() as conn:
        conn.executescript("""
            CREATE TABLE reminders (id INTEGER PRIMARY KEY, text TEXT, date TEXT, time TEXT,
                                    done INTEGER DEFAULT 0);
            INSERT INTO reminders (text, date) VALUES ('Call', '2024-05-15');
            CREATE TABLE drafts (id INTEGER PRIMARY KEY, recipient TEXT, subject TEXT,
                                 body TEXT, reply_to TEXT, changed TEXT);
            INSERT INTO drafts (recipient, subject, body) VALUES ('sam@example.org','Trip','Hi');
        """)
    store.init_db()

    def versions():
        with store.connect() as conn:
            return [
                conn.execute(
                    f"SELECT approval_version FROM {table} WHERE id=1"
                ).fetchone()[0]
                for table in ("drafts", "reminders")
            ]

    original = versions()
    assert all(original)
    store.init_db()
    assert versions() == original
    # The copied rows explicitly include the old revision, as well as the same ID.
    with store.connect() as conn:
        conn.execute("INSERT OR REPLACE INTO reminders SELECT * FROM reminders")
        conn.execute("INSERT OR REPLACE INTO drafts SELECT * FROM drafts")
    assert set(versions()).isdisjoint(original)
