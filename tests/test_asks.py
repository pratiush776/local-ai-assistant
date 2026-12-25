"""What the model asks for, made an operation of the app (`tools.menu`,
`registry.settle`): every entry of the menu, by what its arguments say; what is refused,
and in which words; and how a request reads back to the model and to the person.

The first part settles requests as the engine does (`snapshot.settling`), over a tools
database of the test's own; the second runs whole turns against the scripted model.
"""

import json
from types import SimpleNamespace

import pytest
from fake_model_server import final, reply, tool_call
from test_context_builder import make

from assistant import mail_copy, mail_view, volatile
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.people import store as people
from assistant.tools import edits, menu, pictures, registry, screen, store, which
from assistant.tools import spaces as space_tools

TODAY = "2026-12-22"  # a Tuesday
ADDRESS = "maya.lin@example.com"


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """Tuesday, 9:00 AM; the tools' tables are the test's, with no calendar yet."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "09:00")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def add(table, **row):
    marks = ",".join("?" * len(row))
    with store.connect() as conn:
        conn.execute(
            f"INSERT INTO {table} ({','.join(row)}) VALUES ({marks})",
            tuple(row.values()),
        )


def event(id, title, day=TODAY, start="12:00", end="13:00", **more):
    add(
        "events",
        id=id,
        title=title,
        start=f"{day}T{start}",
        end=f"{day}T{end}",
        **more,
    )


def reminder(id, text, day=TODAY, time=None):
    add("reminders", id=id, text=text, date=day, time=time, done=0)


def draft(id, subject, recipient=ADDRESS):
    add(
        "drafts",
        id=id,
        recipient=recipient,
        subject=subject,
        body="Hi.",
        changed=f"{TODAY}T08:00:00+00:00",
    )


def showing(app, kind, *ids, tab=None, open=None):
    """The screen with a list of `app`: its rows by id, one of them open."""
    rows = tuple((Ref(kind, id), n) for n, id in enumerate(ids, 1))
    opened = Ref(kind, open) if open else None
    return snapshot.Snapshot(
        "s_1", "screen", None, app, What(tab, None, "all"), rows, opened
    )


def settled(name, args, screen=None, waiting=None):
    with snapshot.settling(screen):
        return registry.settle(name, args, waiting=waiting)


def became(name, args, screen=None, waiting=None):
    """The operation the request means, and its arguments."""
    request = settled(name, args, screen, waiting)
    assert "refused" not in request, request
    return request["name"], request["arguments"]


def refused(name, args, screen=None, waiting=None):
    """The reason the request is refused for, which stays under the model's words."""
    request = settled(name, args, screen, waiting)
    assert (request["name"], request["arguments"]) == (name, args)
    assert "said" not in request
    return request["refused"]


# ---------- each entry, by what it says ----------


@pytest.mark.parametrize(
    ("name", "args", "operation", "given"),
    [
        ("day", {}, "day", {}),
        (
            "day",
            {"date": TODAY, "until": "2026-12-24"},
            "day",
            {"date": TODAY, "until": "2026-12-24"},
        ),
        # find
        (
            "find",
            {"what": "events", "words": "dentist"},
            "find_event",
            {"title": "dentist"},
        ),
        (
            "find",
            {"what": "events"},
            "day",
            {"date": TODAY, "until": "2026-12-28"},  # seven days with today
        ),
        ("find", {"what": "reminders"}, "list_reminders", {}),
        (
            "find",
            {"what": "reminders", "words": "bank", "only": "done"},
            "list_reminders",
            {"done": True, "words": "bank"},
        ),
        ("find", {"what": "drafts"}, "list_drafts", {}),
        (
            "find",
            {"what": "people", "words": "Maya"},
            "find_people",
            {"query": "Maya"},
        ),
        ("find", {"what": "people"}, "find_people", {}),
        (
            "find",
            {"what": "notes", "words": "boats"},
            "search_knowledge",
            {"query": "boats"},
        ),
        (
            "find",
            {"what": "notes", "words": "boats", "deep": True},
            "deep_search",
            {"query": "boats"},
        ),
        # open, with nothing on the screen
        ("open", {"what": "Mail"}, "screen", {"action": "open", "app": "Mail"}),
        ("open", {"what": "back"}, "screen", {"action": "back"}),
        ("open", {"what": "Close"}, "screen", {"action": "close"}),
        ("open", {"what": "2"}, "screen", {"action": "open", "number": 2}),
        # the calendar and the reminders
        (
            "add_event",
            {"title": "Dentist", "date": "2026-12-23", "time": "16:00", "minutes": 30},
            "add_event",
            {
                "title": "Dentist",
                "date": "2026-12-23",
                "time": "16:00",
                "duration_min": 30,
            },
        ),
        (
            "add_event",
            {"title": "Lunch", "date": "2026-12-23", "invite": f"{ADDRESS}, a@b.org"},
            "create_calendar_event",
            {
                "title": "Lunch",
                "date": "2026-12-23",
                "participants": f"{ADDRESS}, a@b.org",
            },
        ),
        (
            "add_reminder",
            {"text": "Call the bank", "date": "2026-12-23", "time": "10 AM"},
            "add_reminder",
            {"text": "Call the bank", "date": "2026-12-23", "time": "10:00"},
        ),
        (  # no day: today, while the time is still ahead
            "add_reminder",
            {"text": "Call the bank", "time": "10 AM"},
            "add_reminder",
            {"text": "Call the bank", "time": "10:00", "date": TODAY},
        ),
        (  # and tomorrow once it has passed
            "add_reminder",
            {"text": "Call the bank", "time": "8 AM"},
            "add_reminder",
            {"text": "Call the bank", "time": "08:00", "date": "2026-12-23"},
        ),
        (  # settled by the operation itself into a day and a time
            "add_reminder",
            {"text": "Tea", "in_minutes": 20},
            "add_reminder",
            {"text": "Tea", "date": TODAY, "time": "09:20"},
        ),
        # an email
        (
            "write_email",
            {"to": ADDRESS, "subject": "Friday", "body": "Noon?"},
            "draft_email",
            {"to": ADDRESS, "subject": "Friday", "body": "Noon?"},
        ),
        # the model's own words for what to look through
        (
            "find",
            {"what": "files", "words": "rent"},
            "search_knowledge",
            {"query": "rent"},
        ),
        ("find", {"what": "Calendar", "words": "gym"}, "find_event", {"title": "gym"}),
        # the web, sums and dates
        ("web", {"search": "tides today"}, "web_search", {"query": "tides today"}),
        (
            "web",
            {"page": "https://example.com", "search": "price"},
            "web_fetch",
            {"url": "https://example.com", "query": "price"},
        ),
        # a page named the way people say it; any other text is the reader's to refuse
        *(
            ("web", {"page": page}, "web_fetch", {"url": url})
            for page, url in [
                ("lowtide.studio/jobs", "https://lowtide.studio/jobs"),
                ("www.Example.co.uk", "https://www.Example.co.uk"),
                ("example.com:8443/a?b=c.d", "https://example.com:8443/a?b=c.d"),
                ("http://example.com/a", "http://example.com/a"),
                ("file:///etc/hosts", "file:///etc/hosts"),
                ("someone@example.com", "someone@example.com"),
                ("192.168.0.1/setup", "192.168.0.1/setup"),
                ("localhost:8000", "localhost:8000"),
                ("their jobs page", "their jobs page"),
            ]
        ),
        ("work_out", {"sum": "40 / 0.8"}, "calculate", {"expression": "40 / 0.8"}),
        (
            "work_out",
            {"end": "2026-12-31"},
            "days_between",
            {"start": TODAY, "end": "2026-12-31"},
        ),
        (
            "work_out",
            {"start": "2026-12-25", "days": -10},
            "shift_date",
            {"start": "2026-12-25", "days": -10},
        ),
        (  # which weekday is it?
            "work_out",
            {"start": "2026-12-31"},
            "shift_date",
            {"start": "2026-12-31", "days": 0},
        ),
    ],
)
def test_a_request_becomes_the_operation_it_means(name, args, operation, given):
    assert became(name, args) == (operation, given)


def test_a_day_is_given_with_its_weekday_and_the_two_belong_together():
    event("4", "Lunch with Maya")
    reminder(7, "Call the bank")
    right, wrong = "2026-12-26 (Saturday)", "2026-12-27 (Saturday)"
    asked = [
        ("day", {}, "until"),
        ("add_event", {"title": "Run"}, "date"),
        ("change_event", {"event": "lunch"}, "date"),
        ("add_reminder", {"text": "Run"}, "date"),
        ("change_reminder", {"reminder": "bank"}, "date"),
        ("work_out", {}, "end"),
    ]
    for name, args, key in asked:
        _, given = became(name, {**args, key: right})
        assert given[key] == "2026-12-26", name
        assert refused(name, {**args, key: wrong}) == (
            "2026-12-27 is a Sunday, not a Saturday. The Saturday before it is "
            "2026-12-26, the one after it 2027-01-02."
        )
    assert became("work_out", {"start": right, "days": 7}) == (
        "shift_date",
        {"start": "2026-12-26", "days": 7},
    )


def test_a_time_is_given_as_people_say_it_with_its_half_of_the_day():
    event("4", "Lunch with Maya")
    reminder(7, "Call the bank")
    for name, args in (
        ("add_event", {"title": "Run", "date": "2026-12-26 (Saturday)"}),
        ("change_event", {"event": "lunch"}),
        ("add_reminder", {"text": "Run"}),
        ("change_reminder", {"reminder": "bank"}),
    ):
        for said, kept in (
            ("10 PM", "22:00"),
            ("7:30 am", "07:30"),
            ("21:40", "21:40"),
            ("12:15", "12:15"),
        ):
            _, given = became(name, {**args, "time": said})
            assert given["time"] == kept, name
        for left_open in ("10:00", "11:30", "9"):
            assert refused(name, {**args, "time": left_open}) == (
                f"Nothing done: {left_open!r} may be morning or evening. "
                "Say it like '10 PM'."
            )
    _, given = became("change_reminder", {"reminder": "bank", "time": ""})
    assert given["time"] == ""  # its time is taken away


def test_an_event_a_reminder_and_a_draft_are_named_by_their_words():
    event("4", "Lunch with Maya")
    reminder(7, "Call the bank")
    draft(3, "Friday")

    changed = became("change_event", {"event": "lunch with Maya", "time": "13:00"})
    assert changed == ("update_event", {"event_id": "4", "time": "13:00"})
    assert became("change_event", {"event": "the lunch", "cancel": True}) == (
        "delete_event",
        {"event_id": "4"},
    )
    assert became("change_reminder", {"reminder": "the bank", "done": True}) == (
        "update_reminder",
        {"reminder_id": "7", "done": True},
    )
    assert became("change_reminder", {"reminder": "bank", "delete": True}) == (
        "delete_reminder",
        {"reminder_id": "7"},
    )
    # only what was given of a draft changes
    assert became("write_email", {"draft": "Friday", "body": "One?"}) == (
        "update_draft",
        {"draft_id": "3", "body": "One?"},
    )
    assert became("write_email", {"draft": "Friday", "discard": True}) == (
        "delete_draft",
        {"draft_id": "3"},
    )


def test_a_number_is_a_row_of_the_list_on_the_screen():
    calendar = showing("calendar", "event", "event-4", "event-9")
    assert became("change_event", {"event": "#2", "cancel": True}, calendar) == (
        "delete_event",
        {"number": 2},
    )
    drafts = showing("mail", "draft", "draft-3", "draft-8", tab="drafts")
    assert became("write_email", {"draft": "2", "discard": True}, drafts) == (
        "delete_draft",
        {"draft_id": 8},
    )
    # the one that is open needs no number
    opened = showing("mail", "draft", "draft-3", tab="drafts", open="draft-3")
    assert became("write_email", {"discard": True}, opened) == (
        "delete_draft",
        {"draft_id": "3"},
    )


def on_calendar(*ids):
    """Calendar's Today on the screen: its rows by id, of either kind."""
    rows = tuple((Ref(id.split("-")[0], id), n) for n, id in enumerate(ids, 1))
    return snapshot.Snapshot(
        "s_1", "screen", None, "calendar", What("today", None, "today"), rows, None
    )


@pytest.mark.parametrize(
    ("args", "operation", "given"),
    [
        ({"cancel": True}, "delete_reminder", {}),
        ({"title": "Call them"}, "update_reminder", {"text": "Call them"}),
        (
            {"date": "2026-12-23", "time": "15:00"},
            "update_reminder",
            {"date": "2026-12-23", "time": "15:00"},
        ),
    ],
)
def test_the_number_of_a_reminders_row_asked_as_an_event_changes_that_reminder(
    args, operation, given
):
    calendar = on_calendar("event-4", "reminder-4")
    assert became("change_event", {"event": "2", **args}, calendar) == (
        operation,
        {"number": 2, **given},
    )


@pytest.mark.parametrize(
    ("args", "operation", "given"),
    [
        ({"delete": True}, "delete_event", {}),
        ({"text": "Lunch"}, "update_event", {"title": "Lunch"}),
        (
            {"date": "2026-12-23", "time": "15:00"},
            "update_event",
            {"date": "2026-12-23", "time": "15:00"},
        ),
    ],
)
def test_the_number_of_an_events_row_asked_as_a_reminder_changes_that_event(
    args, operation, given
):
    calendar = on_calendar("event-4", "reminder-4")
    assert became("change_reminder", {"reminder": "#1", **args}, calendar) == (
        operation,
        {"number": 1, **given},
    )


def test_what_the_other_kind_has_no_place_for_is_refused_in_one_sentence():
    calendar = on_calendar("event-4", "reminder-4")
    assert refused("change_event", {"event": "2", "minutes": 45}, calendar) == (
        "Nothing changed: number 2 is a reminder, and a reminder has no length, so ask "
        "again without minutes."
    )
    for args, why in (
        ({"done": True}, "is not ticked off"),
        ({"time": ""}, "always has a time"),
    ):
        assert refused("change_reminder", {"reminder": "1", **args}, calendar) == (
            f"Nothing changed: number 1 is an event, and an event {why}, so ask again "
            "with only a new title, day or time, or to cancel it."
        )


def test_the_list_on_the_screen_says_what_a_number_is_and_its_own_kind_is_as_ever():
    calendar = on_calendar("event-4", "reminder-4")
    assert became("change_event", {"event": "1", "cancel": True}, calendar) == (
        "delete_event",
        {"number": 1},
    )
    assert became("change_reminder", {"reminder": "2", "done": True}, calendar) == (
        "update_reminder",
        {"number": 2, "done": True},
    )
    # Reminders lists no events: its number names no event
    reminders = showing("reminders", "reminder", "reminder-4")
    assert "delete_reminder" not in str(
        settled("change_event", {"event": "1", "cancel": True}, reminders)
    )


def test_words_never_cross_to_the_other_kind():
    reminder(7, "Call the bank", day="2026-12-25", time="14:00")
    said = refused("change_event", {"event": "bank call", "time": "15:00"})
    assert said == (
        'Nothing changed: no event ahead fits "bank call", but a reminder does: '
        "1. Call the bank, Friday, December 25 at 2:00 PM."
    )


def test_a_number_opens_an_email_or_an_item_a_tab_is_the_open_apps(
    demo_mail, monkeypatch
):
    inbox = showing("mail", "mail", "m1", "m2")
    assert became("open", {"what": "2", "words": "price"}, inbox) == (
        "read_email",
        {"number": 2, "find": "price"},
    )
    assert became("open", {"what": "Email 1"}, inbox) == ("read_email", {"number": 1})
    drafts = showing("mail", "draft", "draft-3", tab="drafts")
    # an item says its kind, whatever is on the screen: an email's own tool looks for it
    assert became("open", {"what": "the email 1"}, drafts) == (
        "read_email",
        {"number": 1},
    )
    assert became("open", {"what": "reminder 2"}, inbox) == (
        "screen",
        {"action": "open", "number": 2, "kind": "reminder"},
    )
    assert became("open", {"what": "1"}, drafts) == (
        "screen",
        {"action": "open", "number": 1},
    )
    assert became("open", {"what": "Drafts"}, inbox) == (
        "screen",
        {"action": "tab", "tab": "Drafts"},
    )
    monkeypatch.setattr(space_tools, "names_one", lambda said: said == "Fitness")
    monkeypatch.setitem(registry._BY_NAME, "open_space", registry.get("screen"))
    assert became("open", {"what": "Fitness"}) == ("open_space", {"name": "Fitness"})
    said = refused("open", {"what": "Garden"})
    assert said.startswith('Nothing opened: there is no app, tab or Space called "Gard')
    assert "Calendar" in said and "like 'email 2'" in said


def test_an_event_or_a_reminder_opens_by_its_words():
    event("4", "Dentist", day="2026-12-23")
    reminder(7, "Call the bank")
    opened = {"action": "open", "kind": "event", "id": "4"}
    for said in ("dentist", "the dentist appointment", "event Dentist"):
        assert became("open", {"what": said}) == ("screen", opened), said
    assert became("open", {"what": "reminder about the bank"}) == (
        "screen",
        {"action": "open", "kind": "reminder", "id": "7"},
    )
    # an app comes first
    event("5", "Mail the parcel")
    assert became("open", {"what": "mail"}) == (
        "screen",
        {"action": "open", "app": "mail"},
    )
    assert "no event or reminder ahead" in refused("open", {"what": "event Regatta"})


def test_emails_are_found_and_marked_by_what_the_person_said(demo_mail):
    asked = {"what": "emails", "words": "rent", "who": "Ann", "days": 7}
    assert became("find", {**asked, "only": "unread"}) == (
        "find_emails",
        {"words": "rent", "sender": "Ann", "newer_than_days": 7, "which": "unread"},
    )
    assert became("find", {"what": "emails", "only": "promotions"}) == (
        "find_emails",
        {"which": "promotions"},
    )
    marked = {
        "action": "archive",
        "all": False,
        "who": "Ann",
        "days": 7,
        "only": "starred",
    }
    name, given = became("mark_emails", marked)
    assert name == "mark_emails"
    assert {
        "action": "archive",
        "sender": "Ann",
        "newer_than_days": 7,
        "which": "starred",
    }.items() <= given.items()
    assert "count" not in given  # the newest one, unless they mean every one
    assert became("mark_emails", {**marked, "all": True})[1]["count"] == 10
    newsletters = {**marked, "all": True, "only": "promotions"}
    assert became("mark_emails", newsletters)[1]["which"] == "promotions"
    for action, those in (("read", "all"), ("archive", "all"), ("unstar", "starred")):
        everything = {"action": action, "all": True}
        assert became("mark_emails", everything) == (
            "mark_emails",
            {"action": action, "which": those, "count": 10},
        )
    # the ones numbered are all of them
    picked = {"action": "archive", "all": True, "numbers": [1, 2]}
    assert became("mark_emails", picked)[1] == {"action": "archive", "numbers": [1, 2]}


def test_a_reply_answers_the_email_of_that_number(demo_mail, monkeypatch):
    kept = {"m2": mail_view.Answered("m2", "ann@example.org", "Re: Rent")}
    monkeypatch.setattr(mail_view, "answered", kept.get)
    inbox = showing("mail", "mail", "m1", "m2")

    assert became("write_email", {"reply_to": "2", "body": "Yes."}, inbox) == (
        "draft_email",
        {
            "to": "ann@example.org",
            "subject": "Re: Rent",
            "body": "Yes.",
            "reply_to": "m2",
        },
    )
    elsewhere = {"reply_to": "2", "body": "Yes.", "to": ADDRESS, "subject": "Rent"}
    assert became("write_email", elsewhere, inbox)[1]["to"] == ADDRESS
    assert (
        refused("write_email", {"reply_to": "1", "body": "Yes."}, inbox)
        == menu.NO_SUCH_EMAIL
    )


def test_a_picture_is_made_or_the_last_one_changed(monkeypatch):
    made = SimpleNamespace(asks=True)
    there = {pictures.NAME: made, edits.NAME: made}
    monkeypatch.setattr(registry, "get", there.get)
    drawing = {"description": "a fox"}
    assert menu._picture(drawing, None) == (pictures.NAME, drawing)
    assert menu._picture({**drawing, "change": True}, None) == (
        edits.NAME,
        {"instruction": "a fox"},
    )


def test_what_is_missing_is_said_in_one_sentence():
    assert refused("write_email", {"to": ADDRESS, "subject": "x"}) == menu.NO_TEXT
    assert refused("write_email", {"body": "Hi."}) == menu.NO_RECIPIENT
    assert refused("write_email", {"to": ADDRESS, "body": "Hi."}) == menu.NO_SUBJECT
    assert refused("write_email", {"discard": True}) == menu.WHICH_DRAFT
    assert refused("find", {"what": "notes"}) == menu.NO_WORDS
    assert menu.WHAT in refused("find", {"what": "songs"})
    assert refused("web", {}).startswith("Nothing looked up:")
    assert refused("work_out", {}).startswith("Nothing worked out:")


def test_notes_are_searched_for_what_they_just_said_when_no_words_are_given(tmp_path):
    db = tmp_path / "app.db"
    thread_id = conversations.create_thread(db_path=db)

    def looked_for(**given):
        with snapshot.settling(None, (thread_id, db)):
            asked = {"what": "notes", **given}
            request = registry.settle("find", asked, waiting=None)
        return request.get("refused") or (request["name"], request["arguments"])

    assert looked_for() == menu.NO_WORDS  # nothing was said yet
    for text in ("Morning.", " I keep putting off that call. "):
        turn_id = record.new_turn_id()
        record.append_user(thread_id, turn_id, text, surface="web", db_path=db)
    query = {"query": "I keep putting off that call."}
    assert looked_for() == ("search_knowledge", query)
    assert looked_for(deep=True) == ("deep_search", query)
    assert looked_for(words="Tom") == ("search_knowledge", {"query": "Tom"})


@pytest.fixture
def no_mail(monkeypatch):
    for name in ("find_emails", "read_email", "mark_emails"):
        monkeypatch.delitem(registry._BY_NAME, name, raising=False)


def test_mail_that_is_not_connected_is_refused_with_what_the_person_can_do(no_mail):
    for name, args in [
        ("find", {"what": "emails"}),
        ("mark_emails", {"action": "read", "all": True, "numbers": [1]}),
        ("write_email", {"reply_to": "1", "body": "Yes."}),
    ]:
        assert refused(name, args) == (
            "Not done: their mail is not connected. They can connect Gmail in "
            "Settings, under Connections."
        )


def test_an_operation_named_directly_is_taken_as_it_is():
    asked = {"title": "Dentist", "date": "2026-12-23"}
    assert settled("add_event", asked) == {"name": "add_event", "arguments": asked}
    listed = {"date": TODAY}
    assert settled("list_reminders", listed) == {
        "name": "list_reminders",
        "arguments": listed,
    }


# ---------- a person ----------


@pytest.fixture
def maya():
    """Maya Lin, with a number, an address and three notes."""
    person = people.create_person("Maya Lin", labels=("my sister",))
    people.add_handle(person, "+44 20 7946 0018")
    people.add_handle(person, ADDRESS)
    for note in ("Allergic to nuts", "Moving to York", "Likes York Minster"):
        people.add_note(person, note)
    return person


def test_somebody_new_is_added_and_somebody_saved_is_changed(maya):
    new = {"person": "Ben Okafor", "note": "Runs a cafe", "address": "ben@cafe.org"}
    assert became("save_person", {**new, "relation": "neighbour"}) == (
        "add_person",
        {
            "name": "Ben Okafor",
            "label": "neighbour",
            "note": "Runs a cafe",
            "address": "ben@cafe.org",
        },
    )
    changes = {"note": "Has a dog", "new_name": "Maya Lin-Hall", "address": "m@x.org"}
    assert became("save_person", {"person": "my sister", **changes}) == (
        "update_person",
        {
            "person_id": maya,
            "note": "Has a dog",
            "handle": "m@x.org",
            "new_name": "Maya Lin-Hall",
        },
    )


def test_two_people_of_one_name_are_asked_about(maya):
    people.create_person("Maya Osei", labels=("from work",))
    said = refused("save_person", {"person": "Maya", "note": "Has a dog"})
    assert said.startswith('Nothing changed: 2 people fit "Maya": ')
    assert "Maya Lin (my sister)" in said and "Maya Osei (from work)" in said


def taken_out(maya, forget, **more):
    name, given = became("save_person", {"person": "Maya", "forget": forget, **more})
    assert name == "update_person" and given.pop("person_id") == maya
    return given


def test_one_thing_saved_about_a_person_is_taken_out_by_its_words(maya):
    ben = people.create_person("Ben Okafor")
    people.add_relation(maya, ben, "landlord")
    card = people.get(maya)
    notes = {each["text"]: each["id"] for each in card["notes"]}
    handles = {each["original"]: each["id"] for each in card["handles"]}

    assert taken_out(maya, "nuts") == {"remove_note_id": notes["Allergic to nuts"]}
    assert taken_out(maya, "7946 0018") == {
        "remove_handle_id": handles["+44 20 7946 0018"]
    }
    people.add_note(maya, "An old friend of Ben's, 18 years")
    assert taken_out(maya, "the old number ending in 18") == {
        "remove_handle_id": handles["+44 20 7946 0018"]
    }
    assert taken_out(maya, ADDRESS) == {"remove_handle_id": handles[ADDRESS]}
    assert taken_out(maya, "her landlord") == {
        "remove_relation_id": card["relations"][0]["id"]
    }
    asked = {"person": "Maya", "forget": "everything"}
    assert became("save_person", asked) == ("delete_person", {"person_id": maya})


def test_several_things_or_none_that_fit_are_refused_with_what_is_saved(maya):
    said = refused("save_person", {"person": "Maya", "forget": "York"})
    assert said.startswith('Nothing changed: 2 things saved about Maya Lin fit "York".')
    assert "Moving to York" in said and "Likes York Minster" in said
    said = refused("save_person", {"person": "Maya", "forget": "her birthday"})
    assert said.startswith("Nothing changed: nothing saved about Maya Lin fits")
    assert "Allergic to nuts" in said
    said = refused("save_person", {"person": "Nobody Here", "forget": "everything"})
    assert said == menu.NOBODY.format(name="Nobody Here")


def test_a_note_in_place_of_another_is_one_change_on_one_card(maya):
    name, given = became(
        "save_person",
        {"person": "Maya", "forget": "nuts", "note": "Allergic to shellfish"},
    )
    assert set(given) == {"person_id", "note", "remove_note_id"}
    rows = {row.label: str(row.value) for row in registry.card(name, given).rows}
    assert any("Allergic to nuts" in value for value in rows.values())
    assert any("Allergic to shellfish" in value for value in rows.values())

    assert not registry.run(name, given).failed
    kept = [each["text"] for each in people.get(maya)["notes"]]
    assert "Allergic to shellfish" in kept and "Allergic to nuts" not in kept


# ---------- whole turns ----------


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def chat(db):
    return conversations.create_thread(db_path=db)


@pytest.fixture
def say(model_server, chat, db):
    """`say(text, *replies)`: a turn of the chat, the model answering with `replies`:
    a request as (name, arguments), or its words."""

    def turn(text, *replies, **more):
        model_server.script(
            *(
                reply(each)
                if isinstance(each, str)
                else final(tool_calls=[tool_call(*each)])
                for each in replies
            )
        )
        return list(engine.run_turn(chat, text, surface="web", db_path=db, **more))

    return turn


def answer(chat, db, events, yes=True):
    asked = events[-1]
    assert asked.kind == "approval_request", asked
    return list(
        engine.resolve_approval(chat, asked.data["request_id"], yes, db_path=db)
    )


def requests(chat, db):
    return [
        request
        for entry in record.entries(chat, db_path=db)
        if entry.kind == "assistant"
        for request in entry.payload["requests"]
    ]


def count(table):
    with store.connect() as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


REFUSED = {
    "several": ("change_event", {"event": "standup", "cancel": True}),
    "none": ("change_reminder", {"reminder": "dentist", "delete": True}),
    "nobody": ("save_person", {"person": "Nobody Here", "forget": "everything"}),
    "no address": ("write_email", {"to": "Mark", "subject": "x", "body": "y"}),
    "an unknown argument": ("day", {"when": "today"}),
}


@pytest.mark.parametrize("asked", REFUSED.values(), ids=list(REFUSED))
def test_a_refused_request_runs_nothing_and_asks_nobody(
    say, model_server, chat, db, monkeypatch, asked
):
    event("1", "Standup")
    event("2", "Standup", day="2026-12-23")
    reminder(1, "Call the bank")
    ran = []
    monkeypatch.setattr(registry, "run", lambda *each: ran.append(each))

    events = say("do it", asked, "Which one?")

    assert ran == [] and events[-1].kind == "done"
    assert not [e for e in events if e.kind == "approval_request"]
    [result] = [e for e in events if e.kind == "tool_result"]
    assert result.text == asked[0] and result.data["ok"] is False
    # the model reads the reason under its own request
    *_, own, told = model_server.chats[-1].json["messages"]
    assert own["tool_calls"][0]["function"] == {
        "name": asked[0],
        "arguments": asked[1],
    }
    assert told["content"] == result.data["result"] == requests(chat, db)[0]["refused"]
    assert (count("events"), count("reminders"), count("drafts")) == (2, 1, 0)


def test_several_are_told_apart_by_a_title_and_a_day_when_asked_again(say, chat, db):
    event("1", "Standup")
    event("2", "Standup", day="2026-12-23")
    events = say(
        "cancel tomorrow's standup",
        ("change_event", {"event": "standup", "cancel": True}),
        ("change_event", {"event": "Standup, December 23", "cancel": True}),
    )
    assert events[-1].text == "delete_event"
    assert events[-1].data["args"] == {"event_id": "2"}
    answer(chat, db, events)
    assert count("events") == 1


@pytest.mark.parametrize("named", ["event 13", "calendar event 13"])
def test_an_event_that_was_searched_for_is_opened_on_its_tab_and_read_whole(
    say, model_server, named
):
    note = "Ask about the lease. " * 20 + "The blue folder."
    event("1", "Standup")
    event("13", "Dinner with Blue Sparrow", day="2027-01-24", description=note)
    event("14", "Gym", day="2027-01-25")

    events = say(
        "open the Blue Sparrow dinner",
        ("find", {"what": "events", "words": "Blue Sparrow dinner"}),
        ("open", {"what": named}),
        "It is on your screen.",
    )

    searched, opened = [e.data for e in events if e.kind == "tool_result"]
    assert "#13 " in searched["result"] and "blue folder" not in searched["result"]
    assert "blue folder" in opened["result"] and opened["ok"] is True
    [show] = [e.data for e in events if e.kind == "show"]
    assert (show["app"], show["what"]["tab"], show["open"]) == (
        "calendar",
        "later",
        None,
    )
    assert [row["ref"]["id"] for row in show["rows"]] == ["event-13", "event-14"]


def test_an_event_that_is_over_is_read_and_the_screen_stays(say):
    event(
        "2", "Standup", day="2026-12-01", organizer="ann@x.org", description="Bring it."
    )

    events = say(
        "open the standup of the first",
        ("find", {"what": "events", "words": "standup"}),
        ("open", {"what": "event 2"}),
        "They wanted you to bring it.",
    )

    opened = [e.data for e in events if e.kind == "tool_result"][-1]
    assert "Bring it." in opened["result"] and opened["untrusted"] is True
    assert screen.NOT_LISTED.format(title="Calendar") in opened["result"]
    assert not [e for e in events if e.kind == "show"]


def test_a_refusal_that_quotes_an_invitation_is_others_text(
    say, model_server, db, chat
):
    event("1", "Standup", organizer="ann@x.org")
    event("2", "Standup", day="2026-12-23")
    reminder(1, "Call the bank")
    events = say(
        "cancel the standup and the bank",
        ("change_event", {"event": "standup", "cancel": True}),
        ("change_reminder", {"reminder": "bank", "delete": True}),
    )
    [result] = [e for e in events if e.kind == "tool_result"]
    assert result.data["untrusted"] is True
    told = model_server.chats[-1].json["messages"][-1]["content"]
    assert "<untrusted_content source='change_event'" in told
    # what is deleted after it carries the warning of a calendar somebody writes in
    assert events[-1].kind == "approval_request" and events[-1].data["tainted"] is True
    assert events[-1].data["decision"]["warning"]


# ---------- the model's own words, read back ----------


def test_the_model_reads_its_own_words_before_and_after_a_yes_and_a_restart(
    say, model_server, chat, db
):
    event("4", "Lunch with Maya")
    wrote = {"event": "lunch with Maya", "time": "13:30"}
    events = say("make lunch half past one", ("change_event", wrote))

    [request] = requests(chat, db)
    assert (request["name"], request["said"]) == (
        "update_event",
        {"name": "change_event", "arguments": wrote},
    )
    # the question, the page and the check are about the operation
    assert events[-1].text == "update_event"
    waiting = engine.pending_approval(chat, db_path=db)
    assert (waiting["name"], waiting["args"]) == (
        "update_event",
        {"event_id": "4", "time": "13:30"},
    )

    def read_back(messages):
        [asked] = [m for m in messages if m.get("tool_calls")]
        [told] = [m for m in messages if m["role"] == "tool"]
        assert asked["tool_calls"][0]["function"] == {
            "name": "change_event",
            "arguments": wrote,
        }
        assert told["tool_name"] == "change_event"
        return told["content"]

    # while it waits, a request made of the record alone, as a new process makes it
    read_back(make(record.entries(chat, db_path=db)).messages)

    model_server.script(reply("Done."))
    answer(chat, db, events)
    say("thanks", "Any time.")
    assert "Lunch with Maya" in read_back(model_server.chats[-1].json["messages"])


def test_a_request_recorded_before_there_was_a_menu_of_thirteen_reads_as_it_is():
    old = {"id": "r1", "name": "list_events", "arguments": {"date": TODAY}}
    assert builder.as_said(old) == ("list_events", {"date": TODAY})


# ---------- a correction while a question waits ----------

WAITING = {
    "an event": (
        ("add_event", {"title": "Call Mark", "date": "2026-12-23", "time": "15:00"}),
        ("change_event", {"event": "the call with Mark", "time": "16:00"}),
        "add_event",
        {"title": "Call Mark", "date": "2026-12-23", "time": "16:00"},
    ),
    "a reminder": (
        ("add_reminder", {"text": "Water the plants", "date": "2026-12-23"}),
        ("change_reminder", {"reminder": "plants", "time": "18:00"}),
        "add_reminder",
        {"text": "Water the plants", "date": "2026-12-23", "time": "18:00"},
    ),
    "a draft": (
        ("write_email", {"to": ADDRESS, "subject": "Friday", "body": "Noon?"}),
        ("write_email", {"draft": "the email", "body": "One o'clock?"}),
        "draft_email",
        {"to": ADDRESS, "subject": "Friday", "body": "One o'clock?"},
    ),
}


@pytest.mark.parametrize("each", WAITING.values(), ids=list(WAITING))
def test_a_change_while_the_question_to_add_it_waits_corrects_that_question(
    say, chat, db, each
):
    first, correction, operation, arguments = each
    assert say("add it", first)[-1].text == operation

    events = say("no, make it four", correction)

    assert (events[-1].kind, events[-1].text) == ("approval_request", operation)
    assert events[-1].data["args"] == arguments
    answer(chat, db, events)
    assert count("events") + count("reminders") + count("drafts") == 1


def test_a_stored_event_that_fits_the_words_better_is_the_one_changed(say):
    event("4", "Lunch with Maya")
    say("add a call", ("add_event", {"title": "Call Mark", "date": "2026-12-23"}))
    events = say(
        "move lunch with Maya",
        ("change_event", {"event": "lunch with Maya", "time": "14:00"}),
    )
    assert events[-1].text == "update_event"
    assert events[-1].data["args"] == {"event_id": "4", "time": "14:00"}


# ---------- the address on the card ----------


@pytest.fixture
def wrote(monkeypatch):
    """`wrote((address, name), …)`: who the copy of the mailbox names as senders."""

    def senders(*found):
        door = SimpleNamespace(signed_in=lambda: True, sign_in=lambda: "t")
        monkeypatch.setattr(mail_copy, "door", lambda: door)
        monkeypatch.setattr(mail_copy, "senders", lambda _: list(found))

    return senders


@pytest.mark.parametrize("saved", [True, False])
def test_the_card_says_when_an_address_came_from_an_email(say, wrote, saved):
    wrote((ADDRESS, "Maya Lin"))
    if saved:
        people.add_handle(people.create_person("Maya Lin"), ADDRESS)
    letter = {"to": "Maya", "subject": "Friday", "body": "Noon?"}
    asked = say("write to Maya", ("write_email", letter))[-1]
    assert asked.text == "draft_email" and asked.data["args"]["to"] == ADDRESS
    assert ADDRESS in json.dumps(asked.data["decision"]["rows"])
    note = asked.data["decision"]["note"] or ""
    assert (which.FROM_AN_EMAIL in note) is not saved


# ---------- the same menu everywhere ----------


def test_the_menu_is_the_same_with_and_without_mail_and_in_a_private_chat(
    no_mail, monkeypatch
):
    alone = json.dumps(registry.menu())
    assert len(registry.menu()) == 13 and "find_emails" not in registry.names()
    monkeypatch.setitem(registry._BY_NAME, "find_emails", registry.get("list_drafts"))
    assert json.dumps(registry.menu()) == alone
    token = volatile.current.set(SimpleNamespace(knowledge=False))
    try:
        assert registry.get("find_people") is None
        assert json.dumps(registry.menu()) == alone
    finally:
        volatile.current.reset(token)
