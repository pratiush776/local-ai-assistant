"""Drafts in place of send: the four tools, the turn-loop gating, and the daily
old-drafts sweep.

The assistant never sends. Every draft write asks, with a warning when
the turn read outside text. Listing drafts needs no approval. The old-drafts job offers, once, to delete a draft left untouched for two
weeks.
"""

import sqlite3
from datetime import datetime

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock
from assistant.agent import engine, security, snapshot
from assistant.app_view import Ref
from assistant.jobs import drafts as drafts_job
from assistant.tools import mail, registry, store
from assistant.tools.tool import Card, Row
from gmail_double.mailbox import message_id

PERSONA = "2024-05-16"


def _seed(conn, rows):
    """Seed drafts into the active (temporary or file) database, in order."""
    for r in rows:
        row = {"changed": clock.now().isoformat(), **r}
        conn.execute(
            f"INSERT INTO drafts ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            tuple(row.values()),
        )


# ---------- the tools, on a temporary database (no model) ----------


def test_draft_email_saves_the_row_and_echoes_it():
    with clock.pinned(PERSONA), store.temporary_database():
        out = registry.run(
            "draft_email",
            {
                "to": "mark.davies@gmail.com",
                "subject": "Re: Hiking",
                "body": "Saturday 8am works.",
                "reply_to": "20",
            },
        )
    assert str(out) == (
        "Draft #1 saved, not sent. To: mark.davies@gmail.com · Subject: Re: Hiking\n\n"
        "Saturday 8am works."
    )


def test_a_saved_draft_is_exactly_the_row_the_table_holds():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run(
            "draft_email",
            {"to": "a@b.com", "subject": "s", "body": "b", "reply_to": "20"},
        )
        [row] = mail.drafts()
        assert row == {
            "id": 1,
            "recipient": "a@b.com",
            "subject": "s",
            "body": "b",
            # outside a chat's turn no conversation is in view: "20" names none
            # (`mail_view.reply_link`), so the draft is a new email
            "reply_to": None,
            "changed": clock.now().isoformat(),
        }


def test_list_drafts_is_newest_change_first_then_id():
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn,
            [
                {
                    "recipient": "a@b.com",
                    "subject": "s1",
                    "body": "b1",
                    "changed": "2024-05-01T00:00:00+00:00",
                },
                {
                    "recipient": "c@d.com",
                    "subject": "s2",
                    "body": "b2",
                    "changed": "2024-05-03T00:00:00+00:00",
                },
            ],
        )
        out = str(registry.run("list_drafts", {}))
    assert out == (
        "#2 · To: c@d.com · Subject: s2 · changed 2024-05-03\nb2\n\n"
        "#1 · To: a@b.com · Subject: s1 · changed 2024-05-01\nb1"
    )


def test_no_drafts_says_so():
    with clock.pinned(PERSONA), store.temporary_database():
        assert str(registry.run("list_drafts", {})) == "No drafts."


def test_the_twenty_first_draft_is_not_shown():
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn,
            [
                {
                    "recipient": f"p{i}@b.com",
                    "subject": f"s{i}",
                    "body": f"b{i}",
                    "changed": f"2024-05-{i + 1:02d}T00:00:00+00:00",
                }
                for i in range(21)
            ],
        )
        out = str(registry.run("list_drafts", {}))
    assert "#21" in out and "#1 " not in out  # the oldest (id 1) is the one cut
    assert "[1 more not shown: delete the ones that are finished.]" in out


def test_update_draft_changes_each_field_and_lists_the_changes():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run("draft_email", {"to": "a@b.com", "subject": "s", "body": "b"})
        out = registry.run(
            "update_draft",
            {"draft_id": 1, "to": "c@d.com", "subject": "s2", "body": "b2"},
        )
    assert str(out) == (
        "Draft #1 changed (recipient changed, subject changed, text changed), not sent. "
        "To: c@d.com · Subject: s2\n\nb2"
    )


def test_update_draft_changes_one_field_alone():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run("draft_email", {"to": "a@b.com", "subject": "s", "body": "long"})
        out = registry.run("update_draft", {"draft_id": 1, "body": "short"})
    assert "changed (text changed)" in str(out) and str(out).endswith("short")


def test_changed_moves_when_a_draft_is_changed():
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn,
            [
                {
                    "recipient": "a@b.com",
                    "subject": "s",
                    "body": "b",
                    "changed": "2020-01-01T00:00:00+00:00",
                }
            ],
        )
        registry.run("update_draft", {"draft_id": 1, "body": "new"})
        assert mail.drafts()[0]["changed"] == clock.now().isoformat()


def test_delete_draft_removes_it_and_names_it():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run("draft_email", {"to": "a@b.com", "subject": "s", "body": "b"})
        out = registry.run("delete_draft", {"draft_id": 1})
        assert str(out) == "Deleted draft #1 (To: a@b.com · Subject: s)."
        assert mail.drafts() == []


@pytest.mark.parametrize(
    ("name", "args", "said"),
    [
        (
            "draft_email",
            {"to": "nope", "subject": "s", "body": "b"},
            "'nope' is not an email address.",
        ),
        (
            "draft_email",
            {"to": "a@b.com", "subject": " ", "body": "b"},
            "A draft needs a subject and a text.",
        ),
        (
            "draft_email",
            {"to": "a@b.com", "subject": "s", "body": "  "},
            "A draft needs a subject and a text.",
        ),
        ("update_draft", {"draft_id": 99, "body": "x"}, "No draft with id 99."),
        ("delete_draft", {"draft_id": 99}, "No draft with id 99."),
        (
            "update_draft",
            {"draft_id": 1},
            "Nothing to change: give a new to, subject or body.",
        ),
        (
            "update_draft",
            {"draft_id": 1, "to": "nope"},
            "'nope' is not an email address.",
        ),
    ],
)
def test_a_request_that_can_not_run_is_refused_before_anything_is_written(
    name, args, said
):
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run("draft_email", {"to": "a@b.com", "subject": "s", "body": "b"})
        assert registry.check(name, args) == said


def test_an_update_that_changes_nothing_is_refused():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run("draft_email", {"to": "a@b.com", "subject": "s", "body": "b"})
        assert (
            registry.check("update_draft", {"draft_id": 1, "subject": "s", "body": "b"})
            == "Draft #1 already reads that way."
        )


def test_the_card_of_a_change_shows_the_draft_as_it_will_be_and_as_it_is():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run(
            "draft_email",
            {"to": "mark@example.com", "subject": "Saturday", "body": "8 works.\nEmma"},
        )
        assert registry.card(
            "update_draft",
            {
                "draft_id": 1,
                "to": "sam@example.org",
                "subject": "Sunday",
                "body": "9 works.\nEmma",
            },
        ) == Card(
            kind="draft",
            title="Change this draft?",
            action="Change draft",
            rows=(
                Row("To", "sam@example.org", "mark@example.com"),
                Row("Subject", "Sunday", "Saturday"),
                Row("Text", "9 works.\nEmma", "8 works.\nEmma"),
            ),
            note=None,
            done="Draft changed",
            not_done="Not changed",
            failed="Couldn't change the draft",
            refs=(Ref("draft", "draft-1"),),
        )
        # named by its number, it shows as what it is; what stays has no was
        assert registry.card("update_draft", {"draft_id": 1, "subject": "Hi"}).rows == (
            Row("To", "mark@example.com"),
            Row("Subject", "Hi", "Saturday"),
            Row("Text", "8 works.\nEmma"),
        )


def test_the_card_of_a_delete_names_the_draft():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run(
            "draft_email",
            {"to": "mark@example.com", "subject": "Saturday", "body": "b"},
        )
        assert registry.card("delete_draft", {"draft_id": 1}) == Card(
            kind="draft",
            title="Delete this draft?",
            action="Delete draft",
            rows=(Row("To", "mark@example.com"), Row("Subject", "Saturday")),
            note="This can't be undone.",
            done="Draft deleted",
            not_done="Not deleted",
            failed="Couldn't delete the draft",
            refs=(Ref("draft", "draft-1"),),
        )
        assert registry.card("delete_draft", {"draft_id": 99}).kind == "other"


# ---------- the turn loop: who asks, and when ----------


def _run(tmp_path, text):
    return list(engine.run_turn("t", text, surface="gui", db_path=tmp_path / "rec.db"))


def _decide(tmp_path, ap, yes):
    return list(
        engine.resolve_approval(
            "t", ap.data["request_id"], yes, db_path=tmp_path / "rec.db"
        )
    )


@pytest.mark.parametrize("yes", [True, False])
def test_every_draft_requires_a_decision(tmp_path, model_server, yes):
    with clock.pinned(PERSONA), store.temporary_database():
        model_server.script(
            final(
                tool_calls=[
                    tool_call(
                        "draft_email",
                        {
                            "to": "mark.davies@gmail.com",
                            "subject": "Hi",
                            "body": "Sat works.",
                        },
                    )
                ]
            ),
            reply("Drafted it for you."),
        )
        events = _run(
            tmp_path, "Draft to mark.davies@gmail.com, subject Hi, text Sat works."
        )
        ap = events[-1]
        assert ap.kind == "approval_request" and ap.text == "draft_email"
        assert not mail.drafts()
        assert not any(e.kind in ("tool_call", "show") for e in events)
        card = ap.data["decision"]
        assert (card["kind"], card["action"], card["warning"]) == (
            "draft",
            "Save draft",
            None,
        )
        assert [(r["label"], r["value"]) for r in card["rows"]] == [
            ("To", "mark.davies@gmail.com"),
            ("Subject", "Hi"),
            ("Text", "Sat works."),
        ]
        assert (
            engine.pending_approval("t", db_path=tmp_path / "rec.db")["decision"]
            == card
        )
        outcome = _decide(tmp_path, ap, yes)
        assert outcome[-1].kind == "done"
        if yes:
            [draft] = mail.drafts()
            assert draft["recipient"] == "mark.davies@gmail.com"
            assert draft["body"] == "Sat works."
        else:
            assert not mail.drafts()
        with pytest.raises(engine.ApprovalError):
            _decide(tmp_path, ap, True)
        assert len(mail.drafts()) == int(yes)


@pytest.mark.parametrize("yes", [True, False])
def test_update_draft_waits_even_in_a_clean_turn(tmp_path, model_server, yes):
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn,
            [
                {
                    "recipient": "mark.davies@gmail.com",
                    "subject": "Hi",
                    "body": "The long version.",
                }
            ],
        )
        model_server.script(
            final(
                tool_calls=[
                    tool_call("update_draft", {"draft_id": 1, "body": "Short."})
                ]
            ),
            reply("Shortened it."),
        )
        events = _run(tmp_path, "make the draft shorter")
        ap = events[-1]
        assert ap.kind == "approval_request" and ap.text == "update_draft"
        assert ap.data["decision"]["warning"] is None
        assert mail.drafts()[0]["body"] == "The long version."
        _decide(tmp_path, ap, yes)
        assert mail.drafts()[0]["body"] == ("Short." if yes else "The long version.")


def test_update_draft_asks_with_the_warning_after_a_mail_read(
    tmp_path, model_server, demo_mail
):
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn,
            [
                {
                    "recipient": "mark.davies@gmail.com",
                    "subject": "Hi",
                    "body": "The long version.",
                }
            ],
        )
        model_server.script(final(tool_calls=[tool_call("find_emails", {})]))
        _run(tmp_path, "show me my mail")
        shown = snapshot.last("t", db_path=tmp_path / "rec.db")
        # the Hiking Trip conversation (emails 18, 19, 20), named by its first email
        [number] = [n for ref, n in shown.rows if ref.id == message_id("18")]
        model_server.script(
            final(tool_calls=[tool_call("read_email", {"number": number})]),
            final(
                tool_calls=[
                    tool_call("update_draft", {"draft_id": 1, "body": "Short."})
                ]
            ),
            reply("..."),
        )
        events = _run(tmp_path, f"read email {number} then shorten my draft")
        [read] = [e for e in events if e.kind == "tool_result"]
        assert read.text == "read_email" and read.data["ok"]  # the double served it
        ap = events[-1]
        assert ap.kind == "approval_request" and ap.text == "update_draft"
        assert ap.data["tainted"] is True
        assert ap.data["decision"]["warning"] == security.TAINT_WARNINGS["email"]


def _calendar_then_shorten(tmp_path, model_server, day):
    """A turn that lists the persona's `day`, then shortens the one draft."""
    hi = {
        "recipient": "mark.davies@gmail.com",
        "subject": "Hi",
        "body": "The long one.",
    }
    with store.connect() as conn:
        _seed(conn, [hi])
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": day})]),
        final(
            tool_calls=[tool_call("update_draft", {"draft_id": 1, "body": "Short."})]
        ),
        reply("Done."),
    )
    return _run(tmp_path, "check my calendar, then shorten my draft")


def test_update_draft_asks_with_the_invitation_warning_after_an_invitation_read(
    tmp_path, model_server, monkeypatch
):
    # the persona's day holds invitations (the Team Sync, the introductory meeting):
    # someone else's text, so the change waits, warned
    monkeypatch.setattr(engine, "show_or_question", lambda message, **_: "show")
    with clock.pinned(PERSONA), store.temporary_database():
        events = _calendar_then_shorten(tmp_path, model_server, PERSONA)
        ap = events[-1]
        assert ap.kind == "approval_request" and ap.text == "update_draft"
        assert ap.data["tainted"] is True
        warning = security.TAINT_WARNINGS["calendar event"]
        assert ap.data["decision"]["warning"] == warning
        assert mail.drafts()[0]["body"] == "The long one."  # the change waits


def test_update_draft_asks_after_a_day_of_the_users_own_events(
    tmp_path, model_server, monkeypatch
):
    # the day before holds only the user's own yoga class: nothing to warn about
    monkeypatch.setattr(engine, "show_or_question", lambda message, **_: "show")
    with clock.pinned(PERSONA), store.temporary_database():
        events = _calendar_then_shorten(tmp_path, model_server, "2024-05-14")
        ap = events[-1]
        assert ap.kind == "approval_request" and ap.text == "update_draft"
        assert ap.data["decision"]["warning"] is None
        assert mail.drafts()[0]["body"] == "The long one."
        _decide(tmp_path, ap, True)
        assert mail.drafts()[0]["body"] == "Short."


def test_delete_draft_asks(tmp_path, model_server):
    with clock.pinned(PERSONA), store.temporary_database() as conn:
        _seed(
            conn, [{"recipient": "mark.davies@gmail.com", "subject": "Hi", "body": "x"}]
        )
        model_server.script(
            final(tool_calls=[tool_call("delete_draft", {"draft_id": 1})]),
            reply("Deleted it."),
        )
        ap = _run(tmp_path, "delete the draft to Mark")[-1]
        assert ap.kind == "approval_request" and ap.text == "delete_draft"


# ---------- the old-drafts sweep ----------


@pytest.fixture
def job_db(tmp_path, monkeypatch):
    """A file database the job's tools and record share (as they do in production),
    with the tables made and no event seeding, under the persona's pinned clock."""
    db = tmp_path / "assistant.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    with clock.pinned(PERSONA):
        store.init_db()
        yield db


DAY_30 = datetime.fromisoformat("2024-05-30T00:00:00+00:00")


def _old(recipient, changed):
    return {"recipient": recipient, "subject": "s", "body": "b", "changed": changed}


def _seed_file(db, rows):
    with sqlite3.connect(db) as conn:
        _seed(conn, rows)


def test_nothing_old_opens_no_thread(job_db):
    _seed_file(job_db, [_old("a@b.com", "2024-05-29T00:00:00+00:00")])  # one day old
    assert drafts_job.run_old_drafts(path=job_db, now=DAY_30) is None


def test_a_draft_changed_on_day_ten_is_not_old_on_day_fifteen(job_db):
    _seed_file(job_db, [_old("a@b.com", "2024-05-10T00:00:00+00:00")])
    day15 = datetime.fromisoformat("2024-05-15T00:00:00+00:00")
    assert drafts_job.old_drafts(job_db, now=day15) == []
    day25 = datetime.fromisoformat("2024-05-25T00:00:00+00:00")
    assert [d["id"] for d in drafts_job.old_drafts(job_db, now=day25)] == [1]


def test_two_old_drafts_open_one_thread_and_delete_on_approval(job_db, model_server):
    _seed_file(
        job_db,
        [
            _old("a@b.com", "2024-05-01T00:00:00+00:00"),  # oldest -> id 1, asked first
            _old("c@d.com", "2024-05-02T00:00:00+00:00"),  # id 2
            _old("e@f.com", "2024-05-29T00:00:00+00:00"),  # fresh -> left alone
        ],
    )
    model_server.script(reply("Done with the old drafts."))

    thread_id = drafts_job.run_old_drafts(path=job_db, now=DAY_30)
    assert thread_id is not None

    first = engine.pending_approval(thread_id, db_path=job_db)
    assert first["name"] == "delete_draft" and first["args"]["draft_id"] == 1
    list(engine.resolve_approval(thread_id, first["request_id"], True, db_path=job_db))

    second = engine.pending_approval(thread_id, db_path=job_db)
    assert second["name"] == "delete_draft" and second["args"]["draft_id"] == 2
    list(engine.resolve_approval(thread_id, second["request_id"], True, db_path=job_db))

    assert [d["id"] for d in mail.drafts()] == [3]  # only the fresh one is left


def test_old_drafts_come_through_the_inbox_one_at_a_time(job_db):
    import time

    from assistant.jobs import inbox

    _seed_file(
        job_db,
        [
            _old("a@b.com", "2024-05-01T00:00:00+00:00"),
            _old("c@d.com", "2024-05-02T00:00:00+00:00"),
        ],
    )
    thread_id = drafts_job.run_old_drafts(path=job_db, now=DAY_30)

    [item] = [i for i in inbox.items(db_path=job_db) if i.thread_id == thread_id]
    assert item.waiting["name"] == "delete_draft"
    assert item.waiting["args"]["draft_id"] == 1

    # decide the first through the Inbox (as the user would); the second comes back
    inbox.decide(thread_id, item.waiting["request_id"], True, db_path=job_db)
    pending = None
    for _ in range(100):
        pending = engine.pending_approval(thread_id, db_path=job_db)
        if pending is not None:
            break
        time.sleep(0.05)
    assert pending["name"] == "delete_draft" and pending["args"]["draft_id"] == 2


def test_a_kept_draft_stays_asked_on_its_own_row_after_its_thread_is_gone(job_db):
    # Durability: the "asked" mark lives on the draft row, so the user's keep holds even
    # once the Inbox thread is cleaned up (the 30-day TTL), standing in here as a wipe.
    _seed_file(job_db, [_old("a@b.com", "2024-05-01T00:00:00+00:00")])
    drafts_job.run_old_drafts(path=job_db, now=DAY_30)
    with sqlite3.connect(job_db) as c:
        assert c.execute("SELECT asked FROM drafts WHERE id = 1").fetchone()[0] == 1
        c.execute("DELETE FROM thread_entries")
        c.execute("DELETE FROM conversations")
    later = datetime.fromisoformat("2024-06-30T00:00:00+00:00")
    assert drafts_job.run_old_drafts(path=job_db, now=later) is None


def test_editing_a_draft_clears_the_asked_mark_so_it_can_be_asked_afresh(job_db):
    _seed_file(job_db, [_old("a@b.com", "2024-05-01T00:00:00+00:00")])
    drafts_job.run_old_drafts(path=job_db, now=DAY_30)  # marks asked = 1
    with clock.pinned(PERSONA):  # the user edits it: live again, changed = today
        registry.run("update_draft", {"draft_id": 1, "body": "a reworked body"})
    with sqlite3.connect(job_db) as c:
        assert c.execute("SELECT asked FROM drafts WHERE id = 1").fetchone()[0] == 0
    # two weeks past the edit it is old again, and asked once more
    much_later = datetime.fromisoformat("2024-07-01T00:00:00+00:00")
    assert [d["id"] for d in drafts_job.old_drafts(job_db, now=much_later)] == [1]


@pytest.mark.parametrize("decide", ["approve", "deny", "leave"])
def test_a_draft_asked_about_is_never_asked_about_again(job_db, model_server, decide):
    _seed_file(job_db, [_old("a@b.com", "2024-05-01T00:00:00+00:00")])
    model_server.script(reply("Asked about the old draft."))

    thread_id = drafts_job.run_old_drafts(path=job_db, now=DAY_30)
    pending = engine.pending_approval(thread_id, db_path=job_db)
    if decide == "approve":
        list(
            engine.resolve_approval(
                thread_id, pending["request_id"], True, db_path=job_db
            )
        )
    elif decide == "deny":
        list(
            engine.resolve_approval(
                thread_id, pending["request_id"], False, db_path=job_db
            )
        )
    # "leave": the first run's question is still waiting, undecided

    # a second sweep, a month later, opens no new thread: the draft was asked about once
    later = datetime.fromisoformat("2024-06-30T00:00:00+00:00")
    assert drafts_job.run_old_drafts(path=job_db, now=later) is None


def test_one_yes_cannot_save_a_second_draft(tmp_path, model_server):
    def request(address):
        return final(
            tool_calls=[
                tool_call(
                    "draft_email", {"to": address, "subject": "Hi", "body": "Hello"}
                )
            ]
        )

    with clock.pinned(PERSONA), store.temporary_database():
        model_server.script(
            request("one@example.com"), request("two@example.com"), reply("Done.")
        )
        first = _run(tmp_path, "Draft two messages.")[-1]
        second = _decide(tmp_path, first, True)[-1]
        assert second.kind == "approval_request"
        assert first.data["request_id"] != second.data["request_id"]
        assert [d["recipient"] for d in mail.drafts()] == ["one@example.com"]
        _decide(tmp_path, second, False)
        assert [d["recipient"] for d in mail.drafts()] == ["one@example.com"]


def test_list_header_echo_removed_before_preview_and_write():
    with clock.pinned(PERSONA), store.temporary_database():
        registry.run(
            "draft_email",
            {"to": "jo@example.org", "subject": "Walk", "body": "Meet at ten."},
        )
        header = mail.block(mail.drafts()[0]).partition("\n")[0]
        args = {"draft_id": 1, "body": header + "\nMeet at eleven."}
        assert registry.card("update_draft", args).rows[2].value == "Meet at eleven."
        registry.run("update_draft", args)
        assert mail.drafts()[0]["body"] == "Meet at eleven."
        custom = "To: all club members\nMeet at noon."
        registry.run("update_draft", {"draft_id": 1, "body": custom})
        assert mail.drafts()[0]["body"] == custom
