"""Reminders as an app (`assistant.reminders_view`) in a chat turn, on the real store:
`list_reminders` in a chat turn shows its list (a ``show`` event and a snapshot), tells
the model only how many, and code writes the turn's one line; nothing found opens the
empty list, and the model answers; the rows are the user's own text, never counted as a stranger's; a later
message with no screen reads the chat's last list beside it, as the store has it now;
`update_reminder` and `delete_reminder` take a row's number from the list the reply was
written from, ask with that reminder named (the card's ``refs``), and the yes ends the
turn with code's line naming it, with no id in the result (the model answers after a
no or a failure); the quiet line a change by hand leaves; the small call that tells a
list to see from a question about it.

Today is pinned to `TODAY` (a Friday); the reminders are a store of the test's. The
model is scripted; every test has its own database.
"""

import httpx
import pytest
from fake_model_server import final, reply, tool_call

from assistant import reminders_view
from assistant.agent import engine, snapshot

# The small call itself, as the engine has it before the suite's fake takes its place.
from assistant.agent.engine import show_or_question as asked_show_or_question
from assistant.app_view import Ref
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import registry, store

TODAY = "2026-12-04"  # a Friday

# (text, day, time, done)
REMINDERS = [
    ("Call the bank", "2026-12-02", None, False),  # overdue
    ("Pay rent", "2026-12-04", "09:00", False),
    ("Pick up the parcel", "2026-12-04", "17:00", False),
    ("Dentist", "2026-12-08", None, False),  # this week
    ("Renew the passport", "2027-01-15", None, False),  # later
    ("Buy milk", "2026-12-03", None, True),  # done
]
SHOWN_TODAY = (
    "Reminders is now open on the screen, showing 3 reminders (due today or "
    "overdue). The user can see them. Do not read them out."
)
TODAY_ROWS = (
    "1. Call the bank | Wednesday, December 2 | overdue\n"
    "2. Pay rent | Friday, December 4 at 9:00 AM\n"
    "3. Pick up the parcel | Friday, December 4 at 5:00 PM"
)
TODAY_SHOWN = (
    "Reminders is open on the screen. The user is looking at this list (3 "
    f"reminders):\n{TODAY_ROWS}\nThe user can see this list: do not read it "
    "out. To change a reminder, give its number."
)
# What the model reads of the list once the turn that showed it has ended.
TODAY_LINE = (
    "[A list of 3 reminders was shown here (due today or overdue). Its numbers no "
    "longer apply.]"
)


@pytest.fixture(autouse=True)
def reminders(tmp_path, monkeypatch):
    """Today is `TODAY`, and the reminders are an empty store of the test's."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def add(text, day, at=None, done=False) -> int:
    with store.connect() as conn:
        return conn.execute(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            (text, day, at, int(done)),
        ).lastrowid


def stored(reminder_id):
    with store.connect() as conn:
        return conn.execute(
            "SELECT text,date,time,done FROM reminders WHERE id=?", (reminder_id,)
        ).fetchone()


@pytest.fixture
def seeded():
    """`REMINDERS`, stored: their ids by text."""
    return {text: add(text, day, at, done) for text, day, at, done in REMINDERS}


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def thread(db):
    return conversations.create_thread(db_path=db)


def turn(thread, db, text, **screen):
    """A turn from a surface with no screen, or with the snapshot `screen["screen"]`
    as the message's screen."""
    return list(engine.run_turn(thread, text, surface="web", db_path=db, **screen))


def shows(events):
    return [e.data for e in events if e.kind == "show"]


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def results(events):
    return [e for e in events if e.kind == "tool_result"]


def listed(model_server, thread, db, arguments=None):
    """A first turn that shows today's reminders (code writes its answer: the model's
    next reply asks for no tool, and is dropped unseen)."""
    asked = {"date": TODAY} if arguments is None else arguments
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", asked)]), reply("Held back.")
    )
    return turn(thread, db, "what are my reminders today?")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def tool_contents(model_server, name="list_reminders"):
    return [
        m["content"]
        for m in last_request(model_server)
        if m["role"] == "tool" and m.get("tool_name") == name
    ]


def user_contents(model_server):
    return [m["content"] for m in last_request(model_server) if m["role"] == "user"]


def row(pos, rid, text, when, done=False, overdue=False):
    """A row of the page, its day and time as `REMINDERS` stores them."""
    [(day, at)] = [(day, at) for said, day, at, _ in REMINDERS if said == text]
    return {
        "ref": {"kind": "reminder", "id": str(rid)},
        "pos": pos,
        "text": text,
        "when": when,
        "date": day,
        "time": at,
        "done": done,
        "overdue": overdue,
        "note": None,
    }


# ---------- a list shown ----------


def test_a_lone_list_shows_its_rows_tells_only_how_many_and_code_ends_the_turn(
    seeded, model_server, thread, db
):
    events = listed(model_server, thread, db)

    # the model is asked once more; its reply, with no tool, is not its words
    assert len(model_server.chats) == 2
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (SHOWN_TODAY, True)
    [show] = shows(events)
    assert show["app"] == "reminders"
    assert show["what"] == {"tab": "today", "q": None, "label": "due today or overdue"}
    assert show["rows"] == [
        row(
            1,
            seeded["Call the bank"],
            "Call the bank",
            "Wednesday, December 2",
            overdue=True,
        ),
        row(2, seeded["Pay rent"], "Pay rent", "Friday, December 4 at 9:00 AM"),
        row(
            3,
            seeded["Pick up the parcel"],
            "Pick up the parcel",
            "Friday, December 4 at 5:00 PM",
        ),
    ]
    assert said(events) == "You have 3 reminders today."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == "You have 3 reminders today." and "stopped" not in done.data
    kept = snapshot.last(thread, db_path=db)
    assert [ref.id for ref, _ in kept.rows] == [
        str(seeded["Call the bank"]),
        str(seeded["Pay rent"]),
        str(seeded["Pick up the parcel"]),
    ]
    # the user's own text: nothing counted as a stranger's
    assert result.data["untrusted"] is False
    turn_id = record.entries(thread, db_path=db)[0].turn_id
    assert engine._read_by(record.turn_entries(thread, turn_id, db_path=db)) == []


@pytest.mark.parametrize(
    ("arguments", "answer", "label", "tab"),
    [
        (
            {"date": TODAY, "until": "2026-12-10"},
            "Here are 3 reminders (for the next 7 days).",
            "for the next 7 days",
            "week",
        ),
        ({"done": True}, "Here is 1 reminder (done).", "done", "done"),
        (
            {"date": "2026-12-08"},
            "Here is 1 reminder (on Tuesday, December 8).",
            "on Tuesday, December 8",
            None,
        ),
        ({}, "Here are 5 reminders (not done).", "not done", None),
    ],
)
def test_the_coded_line_and_the_tab_follow_what_was_asked(
    seeded, model_server, thread, db, arguments, answer, label, tab
):
    events = listed(model_server, thread, db, arguments)

    [show] = shows(events)
    assert show["what"] == {"tab": tab, "q": None, "label": label}
    assert said(events) == answer


def test_one_reminder_today_is_said_in_the_singular(model_server, thread, db):
    add("Pay rent", TODAY, "09:00")
    events = listed(model_server, thread, db)
    [result] = results(events)
    assert result.data["result"] == (
        "Reminders is now open on the screen, showing 1 reminder (due today or "
        "overdue). The user can see them. Do not read them out."
    )
    assert said(events) == "You have 1 reminder today."


@pytest.mark.parametrize(
    ("arguments", "what", "answer"),
    [
        (
            {"date": TODAY},
            "due today or overdue",
            "You have 28 reminders today. Showing the first 25.",
        ),
        (
            {},
            "not done",
            "You have 28 reminders (not done). Showing the first 25.",
        ),
    ],
)
def test_a_cut_list_says_how_many_matched_everywhere_it_is_said(
    model_server, thread, db, arguments, what, answer
):
    for i in range(28):
        add(f"Task {i + 1:02d}", TODAY, f"{8 + i // 4:02d}:{i % 4 * 15:02d}")
    events = listed(model_server, thread, db, arguments)

    [result] = results(events)
    assert result.data["result"] == (
        "Reminders is now open on the screen, showing the first 25 of 28 reminders "
        f"({what}). The user can see them. Do not read them out."
    )
    assert said(events) == answer
    [show] = shows(events)
    assert [r["pos"] for r in show["rows"]] == list(range(1, 26))


def test_the_next_turn_reads_the_list_beside_its_message_as_the_store_has_it_now(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    # after the list tool's result, the list reads as one line; the list is read in
    # full beside the message, as the chat's last list
    assert tool_contents(model_server) == [f"{SHOWN_TODAY}\n\n{TODAY_LINE}"]
    assert user_contents(model_server)[-1] == f"{TODAY_SHOWN}\n\nthanks"

    # a reminder marked done by hand: its quiet line, and its row as it is now
    rent = str(seeded["Pay rent"])
    changed = reminders_view.PROVIDER.act(rent, "done")
    line = snapshot.hand_line(thread, "reminders", "done", changed, db_path=db)
    assert line == 'You marked "Pay rent" done.'
    model_server.script(reply("Ok."))
    turn(thread, db, "and now?")
    newest = user_contents(model_server)[-1]
    assert newest.startswith(f"[On the user's screen, by hand: {line}]\n\n")
    assert "\n2. Pay rent | Friday, December 4 at 9:00 AM | done\n" in newest
    assert newest.endswith("\n\nand now?")


EMPTY_TODAY = "[An empty list of reminders was shown here (due today or overdue).]"


def test_nothing_found_opens_the_empty_list_and_the_model_answers(
    model_server, thread, db
):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("Nothing is due today."),
    )
    events = turn(thread, db, "what are my reminders today?")

    # the island opens on the empty list, where the page says there is nothing
    [show] = shows(events)
    assert show["app"] == "reminders"
    assert show["what"] == {"tab": "today", "q": None, "label": "due today or overdue"}
    assert (show["rows"], show["open"]) == ([], None)
    [result] = results(events)
    assert result.data["result"] == "No reminders on 2026-12-04 (Friday)."
    assert said(events) == "Nothing is due today."  # the model's words
    # in its turn the model reads only the result: it says there is nothing
    assert tool_contents(model_server) == ["No reminders on 2026-12-04 (Friday)."]
    kept = snapshot.last(thread, db_path=db)
    assert (kept.source, kept.rows, kept.open) == ("tool", (), None)

    # on a later turn its result, and the empty list it showed
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [
        f"No reminders on 2026-12-04 (Friday).\n\n{EMPTY_TODAY}"
    ]


def test_with_another_list_tool_in_the_turn_the_model_answers_from_both(
    seeded, model_server, thread, db
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_reminders", {"date": TODAY}),
                tool_call("list_events", {"date": TODAY}),
            ]
        ),
        reply("Two reminders today and no events."),
    )
    events = turn(thread, db, "what is on today?")

    reminders = next(e for e in results(events) if e.text == "list_reminders")
    assert reminders.data["ok"] is True
    # code's line names one list only: the model answers what both found
    assert said(events) == "Two reminders today and no events."
    assert len(model_server.chats) == 2


def test_a_list_the_user_switched_to_is_read_beside_the_message(
    seeded, model_server, thread, db
):
    week = reminders_view.PROVIDER.list("week", None, None)
    on_screen = snapshot.from_screen(
        thread,
        {
            "app": "reminders",
            "what": {"tab": "week"},
            "rows": [
                {"ref": item.ref.page(), "pos": n}
                for n, item in enumerate(week.items, 1)
            ],
        },
        db_path=db,
    )
    model_server.script(reply("Ok."))

    turn(thread, db, "and the dentist?", screen=on_screen)

    assert user_contents(model_server)[-1] == (
        "Reminders is open on the screen. The user is looking at this list (3 "
        "reminders):\n"
        "1. Pay rent | Friday, December 4 at 9:00 AM\n"
        "2. Pick up the parcel | Friday, December 4 at 5:00 PM\n"
        "3. Dentist | Tuesday, December 8\n"
        "The user can see this list: do not read it out. To "
        "change a reminder, give its number.\n\nand the dentist?"
    )


def test_an_empty_list_on_the_screen_is_read_as_empty(model_server, thread, db):
    on_screen = snapshot.from_screen(
        thread, {"app": "reminders", "what": {"tab": "today"}, "rows": []}, db_path=db
    )
    model_server.script(reply("All done."))

    turn(thread, db, "anything left?", screen=on_screen)

    assert user_contents(model_server)[-1] == (
        "Reminders is open on the screen. Its list (today) is empty.\n\nanything left?"
    )


# ---------- changing a reminder by its number ----------


def asked_to(model_server, thread, db, name, arguments, text):
    """The turn that asks first."""
    model_server.script(final(tool_calls=[tool_call(name, arguments)]))
    events = turn(thread, db, text)
    assert events[-1].kind == "approval_request", [e.kind for e in events]
    return events


def answered(model_server, thread, db, events, yes, words=None):
    """The user's decision on the question `events` ended with; `words`: the model's
    reply after it (after a yes whose changes end the turn, held back and dropped
    unseen), None when no model is called (the next question is asked first)."""
    calls = len(model_server.chats)
    if words is not None:
        model_server.script(reply(words))
    after = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], yes, db_path=db)
    )
    assert len(model_server.chats) == calls + (words is not None)
    return after


def last_reply(thread, db):
    """The text of the thread's newest reply with text in the record: what the model
    reads."""
    entries = record.entries(thread, db_path=db)
    return [
        e.payload["text"]
        for e in entries
        if e.kind == "assistant" and e.payload["text"]
    ][-1]


# The model's reply after a yes whose changes end the turn: held back, then dropped.
DROPPED = "Done, it is changed."


def fact_line(events):
    """After a yes that ended the turn on its change: the change's fact line, which
    the model reads as the turn's reply and ``done`` carries to be spoken. The person
    is shown the receipt alone: no text after it, neither the line nor the model's
    reply (`DROPPED`)."""
    [done] = [e for e in events if e.kind == "done"]
    assert said(events) == done.text == ""
    assert "stopped" not in done.data
    return done.data["spoken"]


def asked_about(events):
    """The reminder the question `events` ended with is about."""
    [value] = [
        row["value"]
        for row in events[-1].data["decision"]["rows"]
        if row["label"] == "Reminder"
    ]
    return value


def refs(events):
    return events[-1].data["decision"]["refs"]


def test_update_by_number_asks_about_that_reminder_and_code_says_it_after_the_yes(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"number": 2, "done": True},
        "mark the second one as done",
    )
    assert asked_about(events) == "Pay rent"
    assert refs(events) == [{"kind": "reminder", "id": str(seeded["Pay rent"])}]

    after = answered(model_server, thread, db, events, True, DROPPED)

    assert stored(seeded["Pay rent"])["done"] == 1
    [result] = results(after)
    # no id the model could take for a row's number
    assert (result.data["result"], result.data["ok"]) == (
        'Changed "Pay rent" (marked done).',
        True,
    )
    [changed] = [e for e in after if e.kind == "changed"]
    assert changed.data == {
        "refs": [{"kind": "reminder", "id": str(seeded["Pay rent"])}]
    }
    # code says which reminder changed, as the question named it; the model's reply
    # after the yes is dropped
    assert fact_line(after) == 'Done: "Pay rent".'


def test_delete_by_number_asks_about_that_reminder_and_code_says_it_after_the_yes(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "delete_reminder",
        {"number": 1},
        "delete the first one",
    )
    assert refs(events) == [{"kind": "reminder", "id": str(seeded["Call the bank"])}]

    after = answered(model_server, thread, db, events, True, DROPPED)

    assert stored(seeded["Call the bank"]) is None
    [result] = results(after)
    assert result.data["result"] == 'Deleted "Call the bank".'
    assert fact_line(after) == 'Deleted: "Call the bank".'


def test_a_no_changes_nothing_and_the_model_answers(seeded, model_server, thread, db):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_reminder", {"number": 3}, "delete the third"
    )
    after = answered(model_server, thread, db, events, False, "Left it.")
    assert stored(seeded["Pick up the parcel"]) is not None
    assert [e for e in after if e.kind == "changed"] == []
    assert said(after) == "Left it."


def test_a_stale_change_after_the_yes_ends_without_a_model_retry(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"number": 2, "done": True},
        "mark the second one as done",
    )
    with store.connect() as conn:  # gone before the yes
        conn.execute("DELETE FROM reminders WHERE id=?", (seeded["Pay rent"],))
    after = answered(model_server, thread, db, events, True)

    [result] = results(after)
    assert (result.data["result"], result.data["ok"]) == (
        (
            "I couldn't verify the reminder on this card. "
            "Which title and date do you see in Reminders now?"
        ),
        False,
    )
    assert said(after) == result.data["result"]
    assert not any(e.kind == "changed" for e in after)


# ---------- the numbers of one reply ----------


@pytest.mark.parametrize(
    ("first", "second"), [(True, True), (True, False), (False, True)]
)
def test_two_numbers_in_one_reply_name_the_reminders_the_model_saw(
    seeded, model_server, thread, db, first, second
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_reminder", {"number": 1}),
                tool_call("delete_reminder", {"number": 2}),
            ]
        )
    )
    events = turn(thread, db, "delete the first two")
    assert asked_about(events) == "Call the bank"

    events = answered(model_server, thread, db, events, first)
    # whatever the first answer, 2 is still the reminder the model saw second
    assert events[-1].kind == "approval_request"
    assert asked_about(events) == "Pay rent"

    both = first and second
    after = answered(model_server, thread, db, events, second, "Ok.")
    assert (stored(seeded["Call the bank"]) is None) is first
    assert (stored(seeded["Pay rent"]) is None) is second
    assert stored(seeded["Pick up the parcel"]) is not None
    if both:  # one line per change, in the order asked, for the model only
        line = 'Deleted: "Call the bank". Deleted: "Pay rent".'
        assert fact_line(after) == line == last_reply(thread, db)
    else:  # one was declined: the model has something to say
        assert said(after) == "Ok."


def test_a_reminder_a_number_named_that_is_gone_by_its_turn_is_refused(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_reminder", {"number": 2}),
                tool_call("update_reminder", {"number": 2, "done": True}),
            ]
        )
    )
    events = turn(thread, db, "delete the second, and mark it done")
    after = answered(model_server, thread, db, events, True, "It is deleted.")

    assert [r.data["result"] for r in results(after)] == [
        'Deleted "Pay rent".',
        "Reminder 2 is no longer there.",
    ]
    assert not [e for e in after if e.kind == "approval_request"]
    # nothing else touched
    assert stored(seeded["Pick up the parcel"])["done"] == 0
    assert stored(seeded["Call the bank"])["done"] == 0
    assert said(after) == "It is deleted."


def test_a_number_in_the_reply_that_shows_the_first_list_names_nothing(
    seeded, model_server, thread, db
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_reminders", {"date": TODAY}),
                tool_call("delete_reminder", {"number": 1}),
            ]
        ),
        reply("Which one?"),
    )
    events = turn(thread, db, "show today's reminders and delete the first")

    # the model saw no list when it wrote the number: not the one shown since
    refused = [r.data for r in results(events)][1]
    assert refused["ok"] is False
    assert refused["result"].startswith(
        "There is no list of reminders on the screen, so 1 names nothing."
    )
    assert not [e for e in events if e.kind == "approval_request"]
    assert stored(seeded["Call the bank"]) is not None


def test_without_a_reminders_list_the_card_is_the_confirmation(
    seeded, model_server, thread, db
):
    events = asked_to(
        model_server,
        thread,
        db,
        "add_reminder",
        {"text": "Water the plants", "date": TODAY},
        "remind me to water the plants",
    )
    assert refs(events) == []  # an add acts on nothing that exists yet
    after = answered(model_server, thread, db, events, True, DROPPED)

    [result] = results(after)
    assert result.data["result"] == (
        'Added "Water the plants" for 2026-12-04 (Friday).'
    )
    # the model reads the change's line; the person is shown the settled question
    # alone, and the stream carries no fact
    line = 'Added: "Water the plants", Friday, December 4.'
    assert fact_line(after) == line == last_reply(thread, db)
    assert "Water" not in "".join(
        e.text for e in after if e.kind not in ("tool_call", "tool_result")
    )
    [part] = engine.turns(thread, db_path=db)[-1]["parts"][-1:]
    assert part["type"] == "decision" and part["outcome"] == "done"
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert last_request(model_server)[:-1][-1] == {"role": "assistant", "content": line}


def test_the_line_quotes_the_text_plainly(model_server, thread, db):
    text = 'Say "happy birthday" to ' + "Grandma " * 12
    add(text, TODAY)
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_reminder", {"number": 1}, "delete it"
    )
    after = answered(model_server, thread, db, events, True, DROPPED)

    plain = " ".join(text.replace('"', "").split())[:80].rstrip()
    assert len(plain) == 80
    assert fact_line(after) == f'Deleted: "{plain}".'
    assert results(after)[0].data["result"] == f'Deleted "{plain}".'


def test_naming_by_id_still_works(seeded, model_server, thread, db):
    listed(model_server, thread, db)
    parcel = seeded["Pick up the parcel"]
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"reminder_id": parcel, "time": "18:00"},
        "move the parcel to six",
    )
    assert refs(events) == [{"kind": "reminder", "id": str(parcel)}]

    after = answered(model_server, thread, db, events, True, DROPPED)

    assert stored(parcel)["time"] == "18:00"
    [result] = results(after)
    assert result.data["result"] == 'Changed "Pick up the parcel" (time 17:00 → 18:00).'
    assert fact_line(after) == (
        'Changed: "Pick up the parcel", now Friday, December 4 at 6:00 PM.'
    )


@pytest.mark.parametrize(
    ("name", "arguments", "refused"),
    [
        (
            "update_reminder",
            {"number": 7, "done": True},
            (
                "There is no reminder 7 on the list the user was looking at. It has "
                "3 reminders."
            ),
        ),
        (
            "delete_reminder",
            {"number": 0},
            (
                "There is no reminder 0 on the list the user was looking at. It has "
                "3 reminders."
            ),
        ),
        (
            "delete_reminder",
            {},
            (
                "Say which reminder: its number in the list on the screen (number), "
                "or its id (reminder_id)."
            ),
        ),
    ],
)
def test_a_number_not_on_the_screen_is_refused_before_anything_is_asked(
    seeded, model_server, thread, db, name, arguments, refused
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call(name, arguments)]), reply("There is no such one.")
    )
    events = turn(thread, db, "change that one")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (refused, False)
    assert not [e for e in events if e.kind == "approval_request"]


def test_outside_a_chat_turn_a_number_names_nothing(seeded):
    refused = (
        "There is no list of reminders on the screen, so 1 names nothing. Ask the "
        "user which one they mean."
    )
    assert registry.check("update_reminder", {"number": 1, "done": True}) == refused
    assert registry.check("delete_reminder", {"number": 1}) == refused


# ---------- a change by hand ----------


def test_the_quiet_line_of_a_change_by_hand_loses_quotes_and_is_cut(
    model_server, thread, db
):
    text = 'Say "happy birthday" to ' + "Grandma " * 20
    rid = str(add(text, TODAY, done=True))
    model_server.script(reply("Hi."))
    turn(thread, db, "hi")  # the line is written under the chat's latest turn
    changed = reminders_view.PROVIDER.act(rid, "undone")

    line = snapshot.hand_line(thread, "reminders", "undone", changed, db_path=db)

    words = " ".join(text.replace('"', "").split())[:80].rstrip()
    assert line == f'You marked "{words}" not done.'
    assert len(words) == 80 and '"' not in words
    assert changed == [Ref("reminder", rid)]


# ---------- a list to see, or a question about it ----------

# The instruction of the small call, as it was sampled: kept byte for byte.
SAMPLED_SHOW_OR_QUESTION = """\
The user said something to their assistant. The assistant looked up a list (emails, calendar events or reminders) and that whole list is now on the user's screen. Decide whether the list on the screen is already the full answer.
show = yes: they asked what there is, or to see, open, list or check it. Seeing the list answers them. Examples: "show me my emails", "what's on my calendar tomorrow?", "what are my reminders today?", "any unread mail?", "what do I have this week?".
question = no: they asked about one particular thing and need a sentence back: yes or no, who, when, what time, how many, what does it say, is there one about something. Examples: "am I free at 3pm tomorrow?", "who is in the 2pm meeting?", "did Lily email me?", "how many unread emails do I have?".
Answer with exactly one word: show or question."""
TODAY_DETAILS = (
    "Reminders is now open on the screen, showing 3 reminders (due today or overdue):"
    f"\n{TODAY_ROWS}\n{builder.LIST_ANSWER_TAIL}"
)


@pytest.fixture
def question(monkeypatch):
    """The small call says the person asked something about the list; the messages
    it read are kept, in order."""
    read = []

    def asked(message, **_):
        read.append(message)
        return "question"

    monkeypatch.setattr(engine, "show_or_question", asked)
    return read


def test_the_small_call_reads_the_message_alone_after_its_sampled_instruction(
    model_server,
):
    model_server.script(reply(" Question.\n"))
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")

    assert kind == "question"
    assert engine.SHOW_OR_QUESTION == SAMPLED_SHOW_OR_QUESTION
    [call] = model_server.chats
    assert call.json["messages"] == [
        {"role": "system", "content": SAMPLED_SHOW_OR_QUESTION},
        {"role": "user", "content": "did Lily email me?"},
    ]
    assert call.purpose == "show_or_question"
    assert (call.json["think"], call.json["options"]["temperature"]) == (False, 0)
    assert call.json["options"]["num_predict"] == 8
    assert "tools" not in call.json and "format" not in call.json


@pytest.mark.parametrize(
    "answer",
    [
        reply("show"),
        reply("Show."),
        reply("questions"),
        reply("It is a question."),
        reply(""),
    ],
)
def test_any_reply_but_question_is_show(model_server, answer):
    model_server.script(answer)
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")
    assert kind == "show"


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(500, json={"error": "busy"}), httpx.ConnectError("down")],
)
def test_a_call_that_could_not_be_made_is_question(model_server, answer):
    # An answer said over a list costs a sentence; a question left unanswered costs the answer.
    model_server.script(answer)
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")
    assert kind == "question"


def test_a_list_only_to_see_is_shown_and_code_ends_the_turn(
    seeded, model_server, thread, db, monkeypatch
):
    read = []
    monkeypatch.setattr(
        engine, "show_or_question", lambda message, **_: read.append(message) or "show"
    )
    events = listed(model_server, thread, db)

    assert read == ["what are my reminders today?"]  # the message, exactly
    assert said(events) == "You have 3 reminders today."
    assert len(model_server.chats) == 2  # the held reply, dropped
    assert results(events)[0].data["result"] == SHOWN_TODAY


def test_a_question_about_the_list_shows_it_and_the_model_answers_from_its_rows(
    seeded, model_server, thread, db, question
):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("Yes: call the bank, which is overdue."),
    )
    events = turn(thread, db, "is there one about the bank?")

    assert question == ["is there one about the bank?"]
    [show] = shows(events)  # the list is shown all the same
    assert [r["text"] for r in show["rows"]] == [
        "Call the bank",
        "Pay rent",
        "Pick up the parcel",
    ]
    assert said(events) == "Yes: call the bank, which is overdue."  # the model's
    # the model read the rows, numbered as on the screen, with no ids
    assert tool_contents(model_server) == [TODAY_DETAILS]
    assert "#" not in TODAY_DETAILS

    # from the next turn on the list is read as any list shown before: its rows
    # where its result is, then its one line; in full beside the message
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [f"{TODAY_ROWS}\n\n{TODAY_LINE}"]
    assert user_contents(model_server)[-1] == f"{TODAY_SHOWN}\n\nthanks"


def test_a_question_after_a_change_by_hand_reads_the_message_without_its_line(
    seeded, model_server, thread, db, question
):
    listed(model_server, thread, db)
    rent = str(seeded["Pay rent"])
    changed = reminders_view.PROVIDER.act(rent, "done")
    snapshot.hand_line(thread, "reminders", "done", changed, db_path=db)
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("No."),
    )
    turn(thread, db, "anything about milk?")
    assert question == ["what are my reminders today?", "anything about milk?"]
    assert user_contents(model_server)[-1].startswith("[On the user's screen, by hand:")
