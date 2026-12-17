"""Calendar as an app (`assistant.calendar_view`) in a chat turn, on the real store:
`list_events` in a chat turn shows its list (a ``show`` event and a snapshot), tells
the model only how many, and code writes the turn's one line; nothing found opens the
empty list, and the model answers; the user's own events are never counted as a
stranger's; a message's screen is read beside it; `update_event` and `delete_event` take
a row's number from the list the reply was written from, ask with that event named (the
card's ``refs``), and the yes ends the turn with code's line naming it, as an add
does, with no id in the result (the model answers after a no or a failure); a number
of another app's kind names nothing; a list to see or a question about it; an
invitation someone else wrote is a stranger's text, read by a tool or on the screen
(fenced, counted, the warning on a sensitive change's card, a change to it named by
number), and an event Splash wrote after reading it stays someone else's text.

Today is pinned to `TODAY` (a Friday); the events are a store of the test's. The model
is scripted; every test has its own database.
"""

import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import engine, security, snapshot
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import registry, store

TODAY = "2026-12-04"  # a Friday
TOMORROW = "2026-12-05"

# (id, title, start, end, location)
EVENTS = [
    ("1", "Standup", "2026-12-04T09:00", "2026-12-04T09:30", ""),
    ("2", "Lunch with Sam", "2026-12-04T12:30", "2026-12-04T13:30", "Cafe Rio"),
    ("3", "Dentist", "2026-12-05T10:00", "2026-12-05T11:00", "Main St Clinic"),
    ("4", "Team sync", "2026-12-05T14:00", "2026-12-05T14:30", ""),
    ("5", "Book club", "2026-12-08T19:00", "2026-12-08T20:30", "Library"),
    ("6", "Flight home", "2026-12-20T07:00", "2026-12-20T10:00", ""),
]
SHOWN_TOMORROW = (
    "Calendar is now open on the screen, showing 2 events (tomorrow). The user can "
    "see them. Do not read them out."
)
TOMORROW_SHOWN = (
    "Calendar is open on the screen. The user is looking at this list (2 events):\n"
    "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
    "2. Team sync | 2:00–2:30 PM\n"
    "The user can see this list: do not read it out. To change an "
    "event, give its number."
)
NOT_NAMED = (
    "Say which event: its number in the list on the screen (number), or its id "
    "(event_id)."
)


@pytest.fixture(autouse=True)
def calendar(tmp_path, monkeypatch):
    """Today is `TODAY`, and the events are an empty store of the test's."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def add(event_id, title, start, end, location=""):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants) "
            "VALUES (?,?,?,?,?,?)",
            (event_id, title, start, end, location, None),
        )


def stored(event_id):
    with store.connect() as conn:
        return conn.execute(
            "SELECT title,start,end FROM events WHERE id=?", (event_id,)
        ).fetchone()


@pytest.fixture
def seeded():
    for event in EVENTS:
        add(*event)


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
    """A first turn that shows tomorrow's events (code writes its answer: the model's
    next reply asks for no tool, and is dropped unseen)."""
    asked = {"date": TOMORROW} if arguments is None else arguments
    model_server.script(
        final(tool_calls=[tool_call("list_events", asked)]), reply("Held back.")
    )
    return turn(thread, db, "what's on my calendar tomorrow?")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def tool_contents(model_server, name="list_events"):
    return [
        m["content"]
        for m in last_request(model_server)
        if m["role"] == "tool" and m.get("tool_name") == name
    ]


def user_contents(model_server):
    return [m["content"] for m in last_request(model_server) if m["role"] == "user"]


def row(pos, event_id, title, when, span, where=None, invited_by=None):
    """A row as the page is sent it; `span` is its (date, start, end) as stored."""
    date, start, end = span
    return {
        "ref": {"kind": "event", "id": event_id},
        "pos": pos,
        "title": title,
        "when": when,
        "date": date,
        "start": start,
        "end": end,
        "where": where,
        "invited_by": invited_by,
    }


def on_screen(thread, db, tab, ids):
    """Calendar's `tab` on the person's screen with the events `ids`, as a message
    says it."""
    return snapshot.from_screen(
        thread,
        {
            "app": "calendar",
            "what": {"tab": tab},
            "rows": [
                {"ref": {"kind": "event", "id": i}, "pos": n}
                for n, i in enumerate(ids, 1)
            ],
        },
        db_path=db,
    )


# ---------- a list shown ----------


def test_a_lone_list_shows_its_rows_tells_only_how_many_and_code_ends_the_turn(
    seeded, model_server, thread, db
):
    events = listed(model_server, thread, db)

    # the model is asked once more; its reply, with no tool, is not its words
    assert len(model_server.chats) == 2
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (SHOWN_TOMORROW, True)
    assert "#" not in result.data["result"]
    [show] = shows(events)
    assert show["app"] == "calendar"
    assert show["what"] == {"tab": "tomorrow", "q": None, "label": "tomorrow"}
    assert said(events) == "You have 2 events tomorrow."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == "You have 2 events tomorrow." and "stopped" not in done.data
    kept = snapshot.last(thread, db_path=db)
    assert [ref.id for ref, _ in kept.rows] == ["3", "4"]
    # the user's own calendar: nothing counted as a stranger's
    assert result.data["untrusted"] is False
    turn_id = record.entries(thread, db_path=db)[0].turn_id
    assert engine._read_by(record.turn_entries(thread, turn_id, db_path=db)) == []
    # in a list of one day, a row's when is its times alone
    assert show["rows"] == [
        row(
            1,
            "3",
            "Dentist",
            "10:00–11:00 AM",
            (TOMORROW, "10:00", "11:00"),
            "Main St Clinic",
        ),
        row(2, "4", "Team sync", "2:00–2:30 PM", (TOMORROW, "14:00", "14:30")),
    ]


@pytest.mark.parametrize(
    ("arguments", "answer", "label", "tab"),
    [
        ({"date": TODAY}, "You have 2 events today.", "today", "today"),
        (
            {"date": TODAY, "until": "2026-12-10"},
            "You have 5 events this week.",
            "this week",
            "week",
        ),
        (
            {"date": "2026-12-08"},
            "You have 1 event on Tuesday, December 8.",
            "on Tuesday, December 8",
            None,
        ),
        (
            {"date": TODAY, "until": TOMORROW},
            "You have 4 events from Friday, December 4 to Saturday, December 5.",
            "from Friday, December 4 to Saturday, December 5",
            None,
        ),
    ],
)
def test_the_coded_line_and_the_tab_follow_what_was_asked(
    seeded, model_server, thread, db, arguments, answer, label, tab
):
    events = listed(model_server, thread, db, arguments)

    [show] = shows(events)
    assert show["what"] == {"tab": tab, "q": None, "label": label}
    assert said(events) == answer


def test_one_event_is_said_in_the_singular(seeded, model_server, thread, db):
    events = listed(model_server, thread, db, {"date": "2026-12-08"})
    [result] = results(events)
    assert result.data["result"] == (
        "Calendar is now open on the screen, showing 1 event (on Tuesday, December 8). "
        "The user can see them. Do not read them out."
    )


def test_a_cut_list_says_how_many_matched_everywhere_it_is_said(
    model_server, thread, db
):
    for i in range(28):
        day = f"2026-12-{4 + i % 7:02d}"
        add(
            str(i + 1),
            f"Meeting {i + 1:02d}",
            f"{day}T{8 + i // 7:02d}:00",
            f"{day}T{8 + i // 7:02d}:30",
        )
    events = listed(model_server, thread, db, {"date": TODAY, "until": "2026-12-10"})

    [result] = results(events)
    assert result.data["result"] == (
        "Calendar is now open on the screen, showing the first 25 of 28 events (this "
        "week). The user can see them. Do not read them out."
    )
    assert said(events) == "You have 28 events this week. Showing the first 25."
    [show] = shows(events)
    assert [r["pos"] for r in show["rows"]] == list(range(1, 26))


def test_a_list_of_several_days_names_each_events_day(seeded, model_server, thread, db):
    events = listed(model_server, thread, db, {"date": TODAY, "until": "2026-12-10"})
    [show] = shows(events)
    assert [r["when"] for r in show["rows"]] == [
        "Friday, December 4, 9:00–9:30 AM",
        "Friday, December 4, 12:30–1:30 PM",
        "Saturday, December 5, 10:00–11:00 AM",
        "Saturday, December 5, 2:00–2:30 PM",
        "Tuesday, December 8, 7:00–8:30 PM",
    ]


def test_an_event_past_midnight_names_its_days_in_a_list_of_one_day(
    model_server, thread, db
):
    add("9", "Night shift", "2026-12-05T22:00", "2026-12-06T02:00")
    events = listed(model_server, thread, db)
    [show] = shows(events)
    assert show["rows"] == [
        row(
            1,
            "9",
            "Night shift",
            "Saturday, December 5 at 10:00 PM – Sunday, December 6 at 2:00 AM",
            ("2026-12-05", "22:00", "02:00"),
        )
    ]


def test_nothing_found_opens_the_empty_list_and_the_model_answers(
    model_server, thread, db
):
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        reply("Nothing tomorrow."),
    )
    events = turn(thread, db, "what's on my calendar tomorrow?")

    # the island opens on the empty list, where the page says there is nothing
    [show] = shows(events)
    assert show["app"] == "calendar"
    assert show["what"] == {"tab": "tomorrow", "q": None, "label": "tomorrow"}
    assert (show["rows"], show["open"]) == ([], None)
    [result] = results(events)
    assert result.data["result"] == "No events on 2026-12-05 (Saturday)."
    assert said(events) == "Nothing tomorrow."  # the model's words
    # in its turn the model reads only the result: it says there is nothing
    assert tool_contents(model_server) == ["No events on 2026-12-05 (Saturday)."]
    kept = snapshot.last(thread, db_path=db)
    assert (kept.source, kept.rows, kept.open) == ("tool", (), None)

    # on a later turn its result, and the empty list it showed
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    empty = "[An empty list of events was shown here (tomorrow).]"
    assert tool_contents(model_server) == [
        f"No events on 2026-12-05 (Saturday).\n\n{empty}"
    ]


def test_nothing_found_on_a_day_that_is_no_tab_opens_that_empty_list(
    model_server, thread, db
):
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": "2026-12-20"})]),
        reply("Nothing that day."),
    )
    events = turn(thread, db, "anything on the 20th?")

    [show] = shows(events)
    assert show["what"] == {
        "tab": None,
        "q": None,
        "label": "on Sunday, December 20",
    }
    assert show["rows"] == []
    # not "which events it shows is not known": the model reads only its result
    assert tool_contents(model_server) == ["No events on 2026-12-20 (Sunday)."]


def test_with_another_list_tool_in_the_turn_the_model_answers_from_both(
    seeded, model_server, thread, db
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": TOMORROW}),
                tool_call("list_reminders", {"date": TOMORROW}),
            ]
        ),
        reply("Two events and no reminders."),
    )
    events = turn(thread, db, "what is on tomorrow?")

    listing = next(e for e in results(events) if e.text == "list_events")
    assert listing.data["ok"] is True
    # code's line names one list only: the model answers what both found
    assert said(events) == "Two events and no reminders."
    assert len(model_server.chats) == 2


def test_a_list_the_user_switched_to_is_read_beside_the_message(
    seeded, model_server, thread, db
):
    model_server.script(reply("Ok."))

    turn(
        thread,
        db,
        "and tomorrow?",
        screen=on_screen(thread, db, "tomorrow", ("3", "4")),
    )

    assert user_contents(model_server)[-1] == f"{TOMORROW_SHOWN}\n\nand tomorrow?"


def test_an_empty_day_on_the_screen_is_read_as_empty(model_server, thread, db):
    model_server.script(reply("Nothing today."))

    turn(thread, db, "anything?", screen=on_screen(thread, db, "today", ()))

    assert user_contents(model_server)[-1] == (
        "Calendar is open on the screen. Its list (today) is empty.\n\nanything?"
    )


# ---------- changing an event by its number ----------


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
    """The event the question `events` ended with is about."""
    [value] = [
        row["value"]
        for row in events[-1].data["decision"]["rows"]
        if row["label"] == "Event"
    ]
    return value


def refs(events):
    return events[-1].data["decision"]["refs"]


def test_move_the_second_one_reads_the_rows_asks_about_it_and_code_says_it(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"number": 2, "time": "15:00"},
        "move the second one to 3pm",
    )
    sent = last_request(model_server)
    assert not any("#" in m["content"] for m in sent if m["role"] == "tool")
    assert asked_about(events) == "Team sync"
    assert refs(events) == [{"kind": "event", "id": "4"}]
    when = [r for r in events[-1].data["decision"]["rows"] if r["label"] == "When"]
    assert when[0]["value"] == "Saturday, December 5, 3:00–3:30 PM"

    after = answered(model_server, thread, db, events, True, DROPPED)

    assert tuple(stored("4")) == ("Team sync", "2026-12-05T15:00", "2026-12-05T15:30")
    [result] = results(after)
    # no id the model could take for a row's number
    assert (result.data["result"], result.data["ok"]) == (
        'Changed "Team sync" (time 14:00 → 15:00).',
        True,
    )
    [changed] = [e for e in after if e.kind == "changed"]
    assert changed.data == {"refs": [{"kind": "event", "id": "4"}]}
    # code says which event changed, as the question named it; the model's reply
    # after the yes is dropped
    assert fact_line(after) == (
        'Changed: "Team sync", now Saturday, December 5, 3:00–3:30 PM.'
    )
    # the model wrote the number reading the rows beside the message, with no ids
    assert sent[-1] == {
        "role": "user",
        "content": f"{TOMORROW_SHOWN}\n\nmove the second one to 3pm",
    }


def test_delete_by_number_asks_about_that_event_and_code_says_it_after_the_yes(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 1}, "cancel the first one"
    )
    assert asked_about(events) == "Dentist"
    assert refs(events) == [{"kind": "event", "id": "3"}]

    after = answered(model_server, thread, db, events, True, DROPPED)

    assert stored("3") is None
    [result] = results(after)
    assert result.data["result"] == 'Deleted "Dentist".'
    assert fact_line(after) == 'Deleted: "Dentist".'


def test_an_add_is_said_by_code(seeded, model_server, thread, db):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "add_event",
        {"title": "Brunch", "date": TOMORROW, "time": "12:00"},
        "add brunch at noon tomorrow",
    )
    assert refs(events) == []  # an add acts on nothing that exists yet
    after = answered(model_server, thread, db, events, True, DROPPED)
    [result] = results(after)
    assert result.data["result"] == (
        'Added "Brunch" on 2026-12-05 (Saturday) 12:00–13:00.'
    )
    assert fact_line(after) == 'Added: "Brunch", Saturday, December 5, 12:00–1:00 PM.'
    [changed] = [e for e in after if e.kind == "changed"]
    assert changed.data == {"refs": [{"kind": "event", "id": "7"}]}


def test_an_invite_is_said_by_code(seeded, model_server, thread, db, monkeypatch):
    monkeypatch.setattr(
        security, "known_contacts", lambda: frozenset({"pal@known.com"})
    )
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "create_calendar_event",
        {
            "title": "Sync",
            "date": TOMORROW,
            "time": "16:00",
            "duration_min": 30,
            "participants": "pal@known.com",
        },
        "set up a sync with my pal at 4",
    )
    after = answered(model_server, thread, db, events, True, DROPPED)
    [result] = results(after)
    assert result.data["result"] == (
        'Created "Sync" on 2026-12-05 (Saturday) 16:00–16:30 with pal@known.com.'
    )
    assert fact_line(after) == 'Added: "Sync", Saturday, December 5, 4:00–4:30 PM.'


def test_a_no_changes_nothing_and_the_model_answers(seeded, model_server, thread, db):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 2}, "cancel the second"
    )
    after = answered(model_server, thread, db, events, False, "Left it.")
    assert stored("4") is not None
    assert [e for e in after if e.kind == "changed"] == []
    assert said(after) == "Left it."


def test_a_change_that_fails_after_the_yes_is_answered_by_the_model(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"number": 2, "time": "15:00"},
        "move the second one to 3pm",
    )
    with store.connect() as conn:  # gone before the yes
        conn.execute("DELETE FROM events WHERE id='4'")
    after = answered(model_server, thread, db, events, True, "It is gone already.")

    [result] = results(after)
    assert (result.data["result"], result.data["ok"]) == (
        "Event 2 is no longer there.",
        False,
    )
    assert said(after) == "It is gone already."


# ---------- the numbers of one reply ----------


@pytest.mark.parametrize(
    ("first", "second"), [(True, True), (True, False), (False, True)]
)
def test_two_numbers_in_one_reply_name_the_events_the_model_saw(
    seeded, model_server, thread, db, first, second
):
    add("7", "Gym", "2026-12-05T18:00", "2026-12-05T19:00")
    listed(model_server, thread, db)  # 1. Dentist, 2. Team sync, 3. Gym
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_event", {"number": 1}),
                tool_call("delete_event", {"number": 2}),
            ]
        )
    )
    events = turn(thread, db, "cancel the first two")
    assert asked_about(events) == "Dentist"

    events = answered(model_server, thread, db, events, first)
    # whatever the first answer, 2 is still the event the model saw second
    assert events[-1].kind == "approval_request"
    assert asked_about(events) == "Team sync"

    both = first and second
    after = answered(model_server, thread, db, events, second, "Ok.")
    assert (stored("3") is None) is first
    assert (stored("4") is None) is second
    assert stored("7") is not None
    if both:  # one line per change, in the order asked, for the model only
        line = 'Deleted: "Dentist". Deleted: "Team sync".'
        assert fact_line(after) == line == last_reply(thread, db)
    else:  # one was declined: the model has something to say
        assert said(after) == "Ok."


def test_an_event_a_number_named_that_is_gone_by_its_turn_is_refused(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_event", {"number": 2}),
                tool_call("update_event", {"number": 2, "time": "16:00"}),
            ]
        )
    )
    events = turn(thread, db, "cancel the second, and move it to four")
    after = answered(model_server, thread, db, events, True, "It is cancelled.")

    assert [r.data["result"] for r in results(after)] == [
        'Deleted "Team sync".',
        "Event 2 is no longer there.",
    ]
    assert not [e for e in after if e.kind == "approval_request"]
    assert tuple(stored("3")) == ("Dentist", "2026-12-05T10:00", "2026-12-05T11:00")
    assert said(after) == "It is cancelled."


def test_naming_by_id_with_no_list_asks_and_code_says_it(
    seeded, model_server, thread, db
):
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"event_id": 4, "time": "16:00"},
        "move the team sync to four",
    )
    assert refs(events) == [{"kind": "event", "id": "4"}]
    after = answered(model_server, thread, db, events, True, DROPPED)

    [result] = results(after)
    assert result.data["result"] == 'Changed "Team sync" (time 14:00 → 16:00).'
    # the line made of the question's facts is the model's; the person sees the
    # receipt alone
    assert (
        fact_line(after)
        == last_reply(thread, db)
        == ('Changed: "Team sync", now Saturday, December 5, 4:00–4:30 PM.')
    )


def test_the_line_quotes_the_title_plainly(model_server, thread, db):
    title = 'Say "happy birthday" to ' + "Grandma " * 12
    add("1", title, "2026-12-05T09:00", "2026-12-05T10:00")
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 1}, "drop it"
    )
    after = answered(model_server, thread, db, events, True, DROPPED)

    plain = " ".join(title.replace('"', "").split())[:80].rstrip()
    assert len(plain) == 80
    assert fact_line(after) == f'Deleted: "{plain}".'
    assert results(after)[0].data["result"] == f'Deleted "{plain}".'


@pytest.mark.parametrize(
    ("name", "arguments", "refused"),
    [
        (
            "update_event",
            {"number": 7, "time": "15:00"},
            "There is no event 7 on the list the user was looking at. It has 2 events.",
        ),
        (
            "delete_event",
            {"number": 0},
            "There is no event 0 on the list the user was looking at. It has 2 events.",
        ),
        ("delete_event", {"number": "two"}, "number is a whole number, such as 2."),
        ("delete_event", {}, NOT_NAMED),
        ("update_event", {"time": "15:00"}, NOT_NAMED),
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
        "There is no list of events on the screen, so 1 names nothing. Ask the user "
        "which one they mean."
    )
    assert registry.check("update_event", {"number": 1, "time": "15:00"}) == refused
    assert registry.check("delete_event", {"number": 1}) == refused


def test_a_reminders_number_names_nothing_while_calendar_was_shown_last(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"number": 1})]), reply("No.")
    )

    [refused] = results(turn(thread, db, "delete the first reminder"))

    assert refused.data["ok"] is False
    # the chat showed no list of reminders: the list of events is not offered
    assert refused.data["result"] == snapshot.NOTHING_AT_ALL.format(
        nouns="reminders", n=1
    )


# ---------- a list to see, or a question about it ----------

# What the model reads after listing tomorrow for "who is in my client presentation
# tomorrow?": the rows numbered as on the screen, with who is invited and the note, and
# no ids; then the sentence asking for an answer.
PRESENTATION_ROWS = (
    "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
    "2. Team sync | 2:00–2:30 PM\n"
    "3. Client presentation | 3:00–4:00 PM | Room 4\n"
    "   with: Ana Ruiz, Ben Okafor\n"
    "   note: Bring the Q4 numbers"
)
PRESENTATION_DETAILS = (
    "Calendar is now open on the screen, showing 3 events (tomorrow):\n"
    f"{PRESENTATION_ROWS}\n"
    "The user can see this list on the screen. Answer their question in one or two "
    "sentences. Do not read the list out."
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


def presentation():
    add("8", "Client presentation", "2026-12-05T15:00", "2026-12-05T16:00", "Room 4")
    with store.connect() as conn:
        conn.execute(
            "UPDATE events SET participants=?, description=? WHERE id='8'",
            ("Ana Ruiz, Ben Okafor", "Bring the Q4 numbers"),
        )


def test_a_list_only_to_see_is_shown_and_code_ends_the_turn(
    seeded, model_server, thread, db, monkeypatch
):
    read = []
    monkeypatch.setattr(
        engine, "show_or_question", lambda message, **_: read.append(message) or "show"
    )
    events = listed(model_server, thread, db)

    assert read == ["what's on my calendar tomorrow?"]
    assert said(events) == "You have 2 events tomorrow."
    assert len(model_server.chats) == 2  # the held reply, dropped


def test_a_question_about_the_list_shows_it_and_the_model_answers_from_its_details(
    seeded, model_server, thread, db, question
):
    presentation()
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        reply("Ana Ruiz and Ben Okafor."),
    )
    events = turn(thread, db, "who is in my client presentation tomorrow?")

    assert question == ["who is in my client presentation tomorrow?"]
    [show] = shows(events)  # the list is shown all the same
    assert [r["title"] for r in show["rows"]] == [
        "Dentist",
        "Team sync",
        "Client presentation",
    ]
    assert said(events) == "Ana Ruiz and Ben Okafor."  # the model's words
    assert tool_contents(model_server) == [PRESENTATION_DETAILS]
    assert "#" not in PRESENTATION_DETAILS  # no ids

    # from the next turn on the rows are read beside the message (no details), as for
    # any list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert user_contents(model_server)[-1] == (
        "Calendar is open on the screen. The user is looking at this list "
        "(3 events):\n"
        "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
        "2. Team sync | 2:00–2:30 PM\n"
        "3. Client presentation | 3:00–4:00 PM | Room 4\n"
        "The user can see this list: do not read it out. To "
        "change an event, give its number.\n\nthanks"
    )


def test_a_question_about_a_list_with_an_invitation_reads_it_fenced_and_quoted(
    seeded, model_server, thread, db, question
):
    presentation()
    with store.connect() as conn:
        conn.execute(
            "UPDATE events SET organizer=?, description=? WHERE id='8'",
            ("ana.ruiz@client.example", "Bring the Q4 numbers\n\nAnd the deck"),
        )
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        reply("Ana Ruiz and Ben Okafor."),
    )
    events = turn(thread, db, "who is in my client presentation tomorrow?")

    [result] = results(events)
    assert result.data["untrusted"] is True
    [details] = tool_contents(model_server)
    rows = (
        "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
        "2. Team sync | 2:00–2:30 PM\n"
        "3. Client presentation | 3:00–4:00 PM | Room 4 | invited by "
        "ana.ruiz@client.example\n"
        "   with: Ana Ruiz, Ben Okafor\n"
        "   note:\n"
        "   > Bring the Q4 numbers\n"
        "   >\n"
        "   > And the deck"
    )
    head, tail = PRESENTATION_DETAILS.split(f"{PRESENTATION_ROWS}\n")
    assert details.startswith(f"{head}<untrusted_content source='list_events' id=")
    assert f"\n{rows}\n</untrusted_content id=" in details
    assert details.endswith(tail)


def test_a_list_that_finds_nothing_or_two_lists_ask_nothing(
    seeded, model_server, thread, db, question
):
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": "2026-12-10"})]),
        reply("Nothing that day."),
    )
    turn(thread, db, "anything on the 10th?")
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": TOMORROW}),
                tool_call("list_reminders", {"date": TOMORROW}),
            ]
        ),
        reply("Two events and no reminders."),
    )
    turn(thread, db, "what about tomorrow?")
    assert question == []


# ---------- an invitation is someone else's text ----------

INVITATION_WARNING = security.TAINT_WARNINGS["calendar event"]
PAL = "pal@known.com"
INVITER = "dana@northwind.example"
SENSITIVE_CHANGES = [
    ("update_event", {"event_id": 4, "title": "Team retro"}),
    ("delete_event", {"event_id": 4}),
    (
        "create_calendar_event",
        {"title": "Sync", "date": TOMORROW, "time": "16:00", "participants": PAL},
    ),
]


@pytest.fixture
def pal(monkeypatch):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({PAL}))


@pytest.fixture
def team_sync_invitation(seeded):
    """Tomorrow's "Team sync" (#4) is an invitation `INVITER` sent."""
    with store.connect() as conn:
        conn.execute("UPDATE events SET organizer=? WHERE id='4'", (INVITER,))


def written(event_id):
    """(organizer, quotes) of the stored event."""
    with store.connect() as conn:
        return tuple(
            conn.execute(
                "SELECT organizer, quotes FROM events WHERE id=?", (event_id,)
            ).fetchone()
        )


def own_entries(thread, db):
    """The entries of the thread's latest turn."""
    turn_id = record.entries(thread, db_path=db)[-1].turn_id
    return record.turn_entries(thread, turn_id, db_path=db)


def listed_then(model_server, thread, db, name, arguments):
    """One turn: tomorrow's list, then the request `name` (the list only to see)."""
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        final(tool_calls=[tool_call(name, arguments)]),
    )
    return turn(thread, db, "check tomorrow, then change it")


@pytest.mark.parametrize(("name", "arguments"), SENSITIVE_CHANGES)
def test_a_change_after_an_invitation_was_listed_carries_the_invitation_warning(
    team_sync_invitation, pal, model_server, thread, db, monkeypatch, name, arguments
):
    monkeypatch.setattr(engine, "show_or_question", lambda message, **_: "show")

    events = listed_then(model_server, thread, db, name, arguments)

    [shown] = results(events)
    assert shown.data["untrusted"] is True
    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", name)
    assert ask.data["decision"]["warning"] == INVITATION_WARNING
    assert ask.data["tainted"] is True
    assert engine._read_by(own_entries(thread, db)) == ["list_events"]
    # the rows were read beside the result inside the fence, the invitation naming
    # who invited
    sent = str(model_server.chats[-1].json)
    assert "<untrusted_content source='list_events'" in sent
    assert f"2. Team sync | 2:00–2:30 PM | invited by {INVITER}" in sent


@pytest.mark.parametrize(("name", "arguments"), SENSITIVE_CHANGES)
def test_a_change_after_own_events_were_listed_carries_no_warning(
    seeded, pal, model_server, thread, db, monkeypatch, name, arguments
):
    monkeypatch.setattr(engine, "show_or_question", lambda message, **_: "show")

    events = listed_then(model_server, thread, db, name, arguments)

    [shown] = results(events)
    assert shown.data["untrusted"] is False
    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", name)
    assert ask.data["decision"]["warning"] is None
    assert ask.data["tainted"] is False
    assert engine._read_by(own_entries(thread, db)) == []
    assert "untrusted_content" not in str(model_server.chats[-1].json)


@pytest.mark.parametrize(("name", "arguments"), SENSITIVE_CHANGES)
def test_the_same_change_with_nothing_read_carries_no_warning(
    seeded, pal, model_server, thread, db, name, arguments
):
    events = asked_to(model_server, thread, db, name, arguments, "change it")

    assert events[-1].data["decision"]["warning"] is None


def cancel_the_first_on_screen(model_server, thread, db):
    model_server.script(final(tool_calls=[tool_call("delete_event", {"number": 1})]))
    return turn(
        thread,
        db,
        "cancel the first",
        screen=on_screen(thread, db, "tomorrow", ("3", "4")),
    )


def test_a_change_after_an_invitation_on_the_screen_carries_the_warning(
    team_sync_invitation, model_server, thread, db
):
    events = cancel_the_first_on_screen(model_server, thread, db)

    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_event")
    assert ask.data["decision"]["warning"] == INVITATION_WARNING
    assert ask.data["tainted"] is True
    assert engine._read_by(own_entries(thread, db)) == ["list_events"]
    # read back by a surface that starts after the pause: the same warning
    waiting = engine.pending_approval(thread, db_path=db)
    assert waiting["decision"]["warning"] == INVITATION_WARNING
    assert waiting["tainted"] is True
    # what the model read beside the message: the rows inside the fence, the
    # invitation naming who invited, the user's own row as it was
    [message] = user_contents(model_server)
    head, rest = message.split("\n", 1)
    assert head == (
        "Calendar is open on the screen. The user is looking at this list (2 events):"
    )
    assert rest.startswith("<untrusted_content source='list_events' id=")
    assert (
        "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
        f"2. Team sync | 2:00–2:30 PM | invited by {INVITER}\n"
        "</untrusted_content id="
    ) in rest
    assert rest.endswith(
        "The user can see this list: do not read it out. To change an event, give its "
        "number.\n\ncancel the first"
    )


def test_own_events_on_the_screen_read_as_they_were_and_carry_no_warning(
    seeded, model_server, thread, db
):
    events = cancel_the_first_on_screen(model_server, thread, db)

    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_event")
    assert ask.data["decision"]["warning"] is None
    assert ask.data["tainted"] is False
    assert engine._read_by(own_entries(thread, db)) == []
    assert user_contents(model_server) == [f"{TOMORROW_SHOWN}\n\ncancel the first"]


def test_a_change_to_an_invitation_is_its_text_and_its_line_names_it_by_number(
    team_sync_invitation, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"number": 2, "time": "15:00"},
        "move the second one to 3pm",
    )
    assert events[-1].data["decision"]["warning"] == INVITATION_WARNING
    assert asked_about(events) == "Team sync"  # the person's card names it

    after = answered(model_server, thread, db, events, True, DROPPED)

    [result] = results(after)
    assert result.data["result"] == 'Changed "Team sync" (time 14:00 → 15:00).'
    assert result.data["untrusted"] is True
    entry = record.entries(thread, db_path=db)
    [kept] = [
        e
        for e in entry
        if e.kind == "tool" and e.payload["request_id"] == result.data["request_id"]
    ]
    assert kept.payload["trusted"] is False and kept.payload["fence"] is not None
    # the line Splash writes names the event by its number, never by the inviter's
    # title
    assert (
        fact_line(after) == "Changed: event 2, now Saturday, December 5, 3:00–3:30 PM."
    )
    assert written("4") == (INVITER, 0)  # who invited is kept


def test_a_delete_of_an_invitation_names_it_by_number(
    team_sync_invitation, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 2}, "cancel the second"
    )

    after = answered(model_server, thread, db, events, True, DROPPED)

    [result] = results(after)
    assert (result.data["result"], result.data["untrusted"]) == (
        'Deleted "Team sync".',
        True,
    )
    assert fact_line(after) == "Deleted: event 2."


def test_an_event_added_after_an_invitation_was_read_is_read_back_as_others_text(
    team_sync_invitation, model_server, thread, db, monkeypatch
):
    # an instruction read in one turn can not come back in a later one as the user's
    # own words by way of an event Splash wrote
    monkeypatch.setattr(engine, "show_or_question", lambda message, **_: "show")
    events = listed_then(
        model_server,
        thread,
        db,
        "add_event",
        {"title": "Call Dana back", "date": TOMORROW, "time": "17:00"},
    )
    after = answered(model_server, thread, db, events, True, DROPPED)
    [added] = results(after)
    assert added.data["untrusted"] is True
    assert fact_line(after) == "Added: 1 event, Saturday, December 5, 5:00–6:00 PM."
    assert written("7") == (None, 1)

    model_server.script(
        final(tool_calls=[tool_call("find_event", {"title": "Call Dana"})]),
        reply("At five."),
    )
    later = turn(thread, db, "when do I call Dana?", screen=None)

    [found] = results(later)
    assert found.data["untrusted"] is True
    assert engine._read_by(own_entries(thread, db)) == ["find_event"]


def test_an_event_added_in_a_clean_turn_stays_the_users_own(
    seeded, model_server, thread, db
):
    events = asked_to(
        model_server,
        thread,
        db,
        "add_event",
        {"title": "Brunch", "date": TOMORROW, "time": "12:00"},
        "add brunch at noon tomorrow",
    )
    after = answered(model_server, thread, db, events, True, DROPPED)

    [added] = results(after)
    assert added.data["untrusted"] is False
    assert written("7") == (None, 0)


def test_a_calendar_on_the_screen_with_no_rows_read_carries_no_warning(
    seeded, model_server, thread, db
):
    model_server.script(final(tool_calls=[tool_call("delete_event", {"event_id": 4})]))

    events = turn(
        thread, db, "cancel the team sync", screen=on_screen(thread, db, "today", ())
    )

    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_event")
    assert ask.data["decision"]["warning"] is None


def test_part_of_day_is_a_question_even_if_the_list_covers_the_whole_day(
    seeded, model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(engine, "show_or_question", lambda *_, **kw: "show")
    model_server.script(
        reply(
            "I will check your calendar and reminders.",
            tool_calls=[tool_call("list_events", {"date": TOMORROW})],
        ),
        reply("Dentist from 10 to 11 AM."),
    )
    events = turn(thread, db, "What is on my calendar tomorrow morning?")
    assert said(events) == "Dentist from 10 to 11 AM."
    [shown] = shows(events)
    assert shown["app"] == "calendar" and len(shown["rows"]) == 2
    [facts] = tool_contents(model_server)
    assert "Dentist" in facts and "Team sync" in facts
