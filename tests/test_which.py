"""Which event, reminder or draft the words of a request mean, and whose address a name
is (`tools.which`). The tools' tables are the test's own; nobody is asked anything."""

from types import SimpleNamespace

import pytest

from assistant import mail_copy
from assistant.agent import snapshot
from assistant.app_view import Ref, What
from assistant.people import store as people
from assistant.tools import store, which
from assistant.tools.tool import Failure

TODAY = "2026-12-22"  # a Tuesday


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """Tuesday, 9:00 AM, with nothing in the calendar, the reminders or the drafts."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "09:00")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def event(id, title, day=TODAY, at="12:00", end="", **more):
    row = {
        "id": id,
        "title": title,
        "start": f"{day}T{at}",
        "end": f"{day}T{end or f'{int(at[:2]) + 1:02d}{at[2:]}'}",
        **more,
    }
    with store.connect() as conn:
        conn.execute(
            f"INSERT INTO events ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            tuple(row.values()),
        )


def reminder(text, day=TODAY, time=None, done=0):
    with store.connect() as conn:
        return conn.execute(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            (text, day, time, done),
        ).lastrowid


def meant(said, kind=which.EVENT):
    return which.named(said, kind, None)


def why_not(said, kind=which.EVENT):
    with pytest.raises(Failure) as failed:
        which.named(said, kind, None)
    return failed.value


# ---------- a search, and what is opened by its words ----------


@pytest.mark.parametrize(
    ("said", "found", "whole"),
    [
        ("Blue Sparrow dinner", [0], True),  # in any order
        ("the dentist appointment", [1], True),  # what kind of thing it is says nothing
        ("king street", [1], True),
        ("priya", [0, 2], True),
        ("lunch with Priya on Friday", [2], False),  # the most words, not all
        ("the meeting", [3], True),  # unless it stands alone
        ("regatta", [], False),
        ("", [], True),
    ],
)
def test_a_search_finds_what_holds_the_most_words(said, found, whole):
    texts = [
        "Dinner with Blue Sparrow Tech, priya@x.org",
        "Dentist 12 King Street",
        "Lunch, Priya Shah",
        "Meeting room booked",
    ]
    assert which.most_about(said, texts, which.EVENT) == (found, whole)


def test_an_event_or_a_reminder_ahead_is_opened_by_all_its_words():
    event("4", "Dentist", day="2026-12-23", at="16:30")
    event("5", "Portfolio review", participants="priya@x.org")
    call = str(reminder("Call the bank", time="13:00"))
    dentist, review = ("event", "4"), ("event", "5")
    assert which.to_open("the dentist appointment", None) == dentist
    assert which.to_open("dentist on Wednesday", None) == dentist
    assert which.to_open("event with Priya", "event") == review
    assert which.to_open("the meeting with Priya", None) == review
    assert which.to_open("the reminder about the bank", "reminder") == (
        "reminder",
        call,
    )
    # a word it does not hold, another day, only a day or only a kind: nothing is meant
    for said in ("dentist bill", "dentist on Friday", "Wednesday", "my event"):
        assert which.to_open(said, None) is None, said
    assert which.to_open("bank", "event") is None
    assert which.to_open("dentist", "mail") is None


def test_with_no_word_of_what_kind_it_is_only_what_is_called_that_opens():
    event("5", "Portfolio review", participants="priya@x.org")
    reminder("Print the photos")
    assert which.to_open("the portfolio review", None) == ("event", "5")
    for said in ("portfolio", "review with Priya", "photos"):
        assert which.to_open(said, None) is None, said


def test_several_that_could_be_opened_are_named_with_their_kind():
    event("4", "Dentist", day="2026-12-23", at="16:30")
    reminder("Call the dentist", time="13:00")
    assert which.to_open("dentist", None) == ("event", "4")  # its whole title
    event("6", "Dentist call", day="2026-12-29", organizer="ann@x.org")
    with pytest.raises(Failure) as failed:
        which.to_open("call the dentist's", None)
    assert str(failed.value) == (
        "Nothing opened: 2 fit. 1. Dentist call, Tuesday, December 29 at 12:00 PM "
        "(event). 2. Call the dentist, Tuesday, December 22 at 1:00 PM (reminder). If "
        "their words already say which one, ask again with event or reminder before its "
        "whole title, and its day. Otherwise ask them."
    )
    assert failed.value.outside_text


# ---------- by a number ----------


@pytest.mark.parametrize("said", ["2", "#2", "number 2", "the event 2", 2])
def test_a_number_names_a_row_of_the_list_on_the_screen(said):
    event("4", "Standup")
    rows = ((Ref("event", "4"), 1), (Ref("event", "7"), 2))
    seen = snapshot.Snapshot(
        "s_1", "screen", None, "calendar", What("today", None, "today"), rows, None
    )
    with snapshot.settling(seen):
        assert meant(said) == {"number": 2}


def test_words_with_a_number_in_them_are_words():
    event("4", "Year 2 review")
    assert meant("year 2 review") == {"event_id": "4"}


# ---------- by words ----------


def test_words_are_compared_without_case_punctuation_small_words_and_the_kind():
    event("4", "Portfolio review: Priya")
    event("5", "Dentist", location="12 King Street")
    assert meant("the PORTFOLIO review with Priya") == {"event_id": "4"}
    assert meant("my dentist appointment") == {"event_id": "5"}
    assert meant("the one on King Street") == {"event_id": "5"}


def test_an_exact_title_wins_over_a_longer_one():
    event("4", "Team lunch planning")
    event("5", "Team lunch", at="15:00")
    assert meant("team lunch") == {"event_id": "5"}


def test_the_most_words_found_win():
    event("4", "Lunch with Ben", participants="ben@x.org")
    event("5", "Lunch", at="15:00", participants="Maya Lin")
    assert meant("lunch with Maya") == {"event_id": "5"}


@pytest.mark.parametrize(
    ("said", "id"),
    [
        ("Tuesday's standup", "1"),
        ("tomorrow's standup", "2"),
        ("standup on December 24", "3"),
        ("the standup on the 24th", "3"),
        ("standup 2026-12-23", "2"),
        ("the 11 AM standup", "2"),
        ("Wednesday", "2"),
    ],
)
def test_a_day_or_a_time_in_the_words_says_when_it_is(said, id):
    event("1", "Standup", at="10:00")
    event("2", "Standup", day="2026-12-23", at="11:00")
    event("3", "Standup", day="2026-12-24", at="10:00")
    assert meant(said) == {"event_id": id}


def test_a_day_that_is_part_of_the_title_is_a_word_of_it():
    event("1", "Tuesday sync", day="2026-12-24")
    event("2", "Standup")
    assert meant("tuesday sync") == {"event_id": "1"}


def test_only_what_is_still_ahead_is_meant():
    event("1", "Standup", at="07:00")  # over
    event("2", "Standup", day="2026-12-23")
    assert meant("standup") == {"event_id": "2"}
    reminder("Call the bank", done=1)
    late = reminder("Call the bank", day="2026-12-20")  # overdue: still to do
    assert meant("the bank", which.REMINDER) == {"reminder_id": str(late)}


def test_several_that_fit_are_listed_and_the_whole_title_and_day_tell_them_apart():
    event("1", "Standup")
    event("2", "Standup", day="2026-12-23")
    failure = why_not("standup")
    assert str(failure) == (
        "Nothing changed: 2 fit. "
        "1. Standup, Tuesday, December 22 at 12:00 PM. "
        "2. Standup, Wednesday, December 23 at 12:00 PM. "
        "If their words already say which one, ask again with its whole title and its "
        "day. Otherwise ask them."
    )
    assert failure.outside_text is False
    # asked again in the words the refusal lists
    assert meant("Standup, Wednesday, December 23 at 12:00 PM") == {"event_id": "2"}


def test_two_on_one_day_are_told_apart_by_their_time():
    event("1", "Standup", at="10:00")
    event("2", "Standup", at="16:00")
    assert "2 fit" in str(why_not("today's standup"))
    assert meant("Standup, Tuesday, December 22 at 4:00 PM") == {"event_id": "2"}


def test_at_most_five_are_listed():
    for n in range(7):
        event(str(n), "Standup", day=f"2026-12-{23 + n}")
    said = str(why_not("standup"))
    assert "7 fit, these are the first 5" in said
    assert "5. Standup" in said and "6. Standup" not in said


def test_none_that_fits_is_refused_with_what_is_next():
    for n, title in enumerate(["Standup", "Lunch", "Review", "Gym"]):
        event(str(n), title, at=f"{10 + n}:00")
    said = str(why_not("dentist"))
    assert said.startswith(
        'Nothing changed: nothing ahead fits "dentist". Next up: 1. '
    )
    assert "3. Review" in said and "Gym" not in said
    nothing = str(why_not("dentist", which.REMINDER))
    assert nothing == "Nothing changed: there are no reminders ahead."
    assert str(why_not("rent", which.DRAFT)) == which.NO_DRAFTS


def test_words_that_fit_only_the_other_kind_are_refused_naming_it():
    event("4", "Regatta", day="2026-12-24")
    reminder("Call the bank", day="2026-12-25", time="14:00")
    assert str(why_not("bank call")) == (
        'Nothing changed: no event ahead fits "bank call", but a reminder does: '
        "1. Call the bank, Friday, December 25 at 2:00 PM."
    )
    assert str(why_not("the regatta", which.REMINDER)) == (
        'Nothing changed: no reminder ahead fits "the regatta", but an event does: '
        "1. Regatta, Thursday, December 24 at 12:00 PM."
    )
    # what fits neither names what is next of the kind asked for
    assert "Regatta" in str(why_not("opera"))
    # one of the kind asked for comes first
    event("5", "Bank call", day="2026-12-26")
    assert meant("bank call")["event_id"] == "5"


def test_several_of_the_other_kind_are_listed_at_most_five():
    for n in range(6):
        reminder(f"Call number {n}", day=f"2026-12-{23 + n}")
    said = str(why_not("call"))
    assert said.startswith(
        'Nothing changed: no event ahead fits "call", but 6 reminders do, these are '
        "the first 5: 1. Call number 0"
    )
    assert "Call number 4" in said and "Call number 5" not in said


def test_an_invitation_named_for_a_reminder_is_others_text():
    event("4", "Regatta", organizer="ann@x.org")
    assert why_not("regatta", which.REMINDER).outside_text is True


@pytest.mark.parametrize("said", ["sync", "dentist"])
def test_a_refusal_that_shows_an_invitations_title_is_others_text(said):
    event("1", "Sync, all of you", organizer="ann@x.org")
    event("2", "Sync with Ben", day="2026-12-23")
    assert why_not(said).outside_text is True


# ---------- a name's address ----------


@pytest.fixture
def wrote(monkeypatch):
    """`wrote((address, name), …)`: who the copy of the mailbox names as senders."""

    def senders(*found):
        door = SimpleNamespace(signed_in=lambda: True)
        monkeypatch.setattr(mail_copy, "door", lambda: door)
        monkeypatch.setattr(mail_copy, "senders", lambda _: list(found))

    return senders


def person(name, *addresses, label=None):
    id = people.create_person(name, labels=(label,) if label else ())
    for address in addresses:
        people.add_handle(id, address)


def test_an_address_stays_and_a_saved_persons_comes_before_the_mailbox(wrote):
    person("Mark Davies", "mark@davies.org", label="my landlord")
    wrote(("mark.elsewhere@x.org", "Mark Davies"))
    assert which.address("new@x.org") == "new@x.org"
    assert which.address("Mark") == "mark@davies.org"
    assert which.address("my landlord") == "mark@davies.org"


def test_somebody_not_saved_is_found_among_who_wrote_to_them(wrote):
    wrote(("priya@studio.org", "Priya Shah"), ("ben@x.org", "Ben Okafor"))
    assert which.address("Priya") == "priya@studio.org"
    # every word of the name, as whole words
    with pytest.raises(Failure):
        which.address("Priya Okafor")
    with pytest.raises(Failure):
        which.address("Pri")


def test_several_addresses_are_refused_with_each_name_and_address(wrote):
    person("Mark Davies", "mark@davies.org", "mark@work.org")
    with pytest.raises(Failure) as failed:
        which.address("Mark")
    said = str(failed.value)
    assert "Mark Davies <mark@davies.org>" in said
    assert "Mark Davies <mark@work.org>" in said
    assert failed.value.outside_text is False

    wrote(("a@x.org", "Ana Ruiz"), ("ana@y.org", "Ana Ruiz"))
    with pytest.raises(Failure) as failed:
        which.address("Ana")
    assert failed.value.outside_text is True  # the names senders write under


def test_nobody_is_refused_and_a_private_chat_looks_nobody_up():
    with pytest.raises(Failure) as failed:
        which.address("Mark")
    assert str(failed.value) == (
        'Nothing written: no address for "Mark". Ask them for it.'
    )
    person("Mark Davies", "mark@davies.org")
    with pytest.raises(Failure) as failed:
        which.address("Mark", closed=True)
    assert str(failed.value) == which.PEOPLE_CLOSED
    assert which.address("mark@davies.org", closed=True) == "mark@davies.org"
