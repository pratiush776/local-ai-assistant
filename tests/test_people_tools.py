"""People — Phase 1 commit 1: identity resolution and the four tools (find_people,
add_person, update_person, delete_person), plus a person's mail and meetings reached by
their address through the existing search tools.

Deterministic: no model, no network; a fresh in-memory database per test. The approval
flow (a write asks before it runs) is the engine's — here the tools are run directly, as
the other tool suites do.
"""

import pytest

from assistant.agent import security
from assistant.app_view import Ref
from assistant.people import store as people
from assistant.tools import registry, store
from assistant.tools.tool import Card, Row
from gmail_double.mailbox import message_id


@pytest.fixture
def db():
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


def test_every_change_names_the_person_it_was_made_to_as_knowledge_lists_them(db):
    for tool, args in (
        ("add_person", {"name": "Mark Davies"}),
        ("update_person", {"person_id": 1, "note": "Likes hiking."}),
        ("delete_person", {"person_id": 1}),
    ):
        result = registry.run(tool, args)
        assert result.data == {"changed": [Ref("person", "person-1")]}, tool


# ---------- resolution ----------


def test_a_name_alone_creates_a_person_and_resolves_by_name_label_and_token(db):
    pid = people.create_person("Mark Davies", labels=("my hiking friend",))
    assert [p for p, _ in people.find("Mark Davies")] == [pid]
    assert [p for p, _ in people.find("my hiking friend")] == [pid]
    assert [p for p, _ in people.find("mark")] == [pid]  # a token, case-insensitive


def test_two_marks_both_resolve_from_the_shared_first_name(db):
    d = people.create_person("Mark Davies")
    j = people.create_person("Mark Johnson")
    assert [p for p, _ in people.find("Mark")] == [d, j]  # both are candidates
    assert [p for p, _ in people.find("Davies")] == [d]  # the surname disambiguates


def test_resolution_by_handle_is_exact_and_case_insensitive(db):
    pid = people.create_person("Mark Davies")
    people.add_handle(pid, "mark.davies@hotmail.com", confirmed=True)
    assert people.resolve_handle("Mark.Davies@Hotmail.com") == pid
    assert [p for p, _ in people.find("mark.davies@hotmail.com")] == [pid]


def test_no_match_is_empty(db):
    people.create_person("Mark Davies")
    assert people.find("Nobody") == []


def test_an_id_is_never_reused_after_a_delete(db):
    first = people.create_person("Mark Davies")
    people.delete_person(first)
    second = people.create_person("Mark Johnson")
    assert second != first  # AUTOINCREMENT: the removed id does not come back


# ---------- the four tools ----------


def test_add_person_then_find(db):
    text, failed = run("add_person", name="Mark Davies", label="my hiking friend")
    assert not failed and "#1 Mark Davies (my hiking friend)" in text
    found, _ = run("find_people", query="Mark")
    assert "Mark Davies" in found and "my hiking friend" in found


def test_add_person_needs_a_name(db):
    _, failed = run("add_person", name="   ")
    assert failed


def test_find_people_disambiguates_two_marks(db):
    run("add_person", name="Mark Davies", label="my hiking friend")
    run("add_person", name="Mark Johnson", label="work")
    text, _ = run("find_people", query="Mark")
    assert "2 people match" in text
    assert "Mark Davies" in text and "Mark Johnson" in text
    assert "ask" in text.lower()


def test_find_people_no_match_is_explicit_not_empty(db):
    text, failed = run("find_people", query="Nobody")
    assert not failed and "No saved person matches" in text


def test_update_person_adds_a_handle_and_a_note(db):
    pid = people.create_person("Mark Davies")
    _, failed = run(
        "update_person",
        person_id=pid,
        handle="mark.davies@hotmail.com",
        note="Loves Thai food.",
    )
    assert not failed
    card = people.get(pid)
    assert card["handles"][0]["original"] == "mark.davies@hotmail.com"
    assert any("Thai" in n["text"] for n in card["notes"])


def test_update_person_removes_a_detail(db):
    pid = people.create_person("Mark Davies")
    nid = people.add_note(pid, "a passing remark")
    _, failed = run("update_person", person_id=pid, remove_note_id=nid)
    assert not failed and people.get(pid)["notes"] == []


def test_update_person_with_nothing_to_change_is_refused(db):
    pid = people.create_person("Mark Davies")
    _, failed = run("update_person", person_id=pid)
    assert failed


def test_delete_person_removes_the_card_and_all_details(db):
    pid = people.create_person("Mark Davies")
    people.add_handle(pid, "mark.davies@hotmail.com")
    text, failed = run("delete_person", person_id=pid)
    assert not failed and "Removed Mark Davies" in text
    assert people.get(pid) is None and people.find("Mark") == []


def test_a_tool_on_an_unknown_person_is_refused(db):
    _, failed = run("delete_person", person_id=999)
    assert failed


# ---------- a person's correspondence reached by address ----------


def test_find_emails_by_address_finds_a_persons_mail(db, demo_mail):
    found = registry.run("find_emails", {"words": "mark.davies@hotmail.com"})
    assert not found.failed
    shown = {ref.id for ref, _ in found.data["shown"]["rows"]}
    # the Hiking Trip conversation (emails 18, 19, 20), named by its first email
    assert shown == {message_id("18")}


def test_find_event_by_participant_address_finds_meetings(db):
    text, failed = run("find_event", title="mark.johnson@bluesparrowtech.com")
    assert not failed and "#1" in text and "#7" in text


# ---------- the trust-change warning floor ----------


def test_a_people_write_after_outside_text_earns_the_trust_warning():
    # A People write changes who the user trusts, so in a turn that read a stranger's text
    # it must carry the warning banner (a planted line could try to add itself as trusted);
    # in a clean turn it does not. A plain look-up (find_people) never warns.
    read = [("read_email", "gmail")]
    for name in ("add_person", "update_person", "delete_person"):
        tool = registry.get(name)
        assert security.taint_warning(tool, read=read) is not None, name
        assert security.taint_warning(tool, read=[]) is None, name
    assert security.taint_warning(registry.get("find_people"), read=read) is None


def test_the_warning_names_what_was_read():
    tool = registry.get("delete_person")

    def warning(*read):
        return security.taint_warning(tool, read=list(read))

    email, page, file, event = (
        security.TAINT_WARNINGS[kind]
        for kind in ("email", "web page", "file", "calendar event")
    )
    assert email == (
        "Splash read an email before asking this. Emails can carry hidden "
        "instructions, so check this is what you asked for."
    )
    assert page == (
        "Splash read a web page before asking this. Pages can carry hidden "
        "instructions, so check this is what you asked for."
    )
    assert file == (
        "Splash read a file before asking this. Files can carry hidden "
        "instructions, so check this is what you asked for."
    )
    for name in ("find_emails", "read_email"):
        assert warning((name, "gmail")) == email
    for name in ("web_search", "web_fetch"):
        assert warning((name, None)) == page
    assert event == (
        "Splash read an invitation someone else wrote before asking this. Invitations "
        "can carry hidden instructions, so check this is what you asked for."
    )
    for name in ("search_knowledge", "deep_search"):
        assert warning((name, None)) == file
    # the calendar's tools, read once a result of theirs held an invitation
    for name in ("list_events", "find_event", "update_event", "delete_event"):
        assert warning((name, None)) == event
    assert (
        warning(("read_page", "notion"))
        == security.SOMEONE_ELSES_TEXT
        == (
            "Splash read someone else's text before asking this. It can carry hidden "
            "instructions, so check this is what you asked for."
        )
    )
    # with several, the first of an email, a web page, a file, an invitation
    assert warning(("search_knowledge", None), ("web_fetch", None)) == page
    assert warning(("web_fetch", None), ("read_email", "gmail")) == email
    assert warning(("read_page", "notion"), ("deep_search", None)) == file
    assert warning(("list_events", None), ("read_email", "gmail")) == email
    assert warning(("find_event", None), ("deep_search", None)) == file
    assert warning(("list_events", None), ("read_page", "notion")) == event
    # not a sensitive tool: no warning, whatever was read
    assert (
        security.taint_warning(
            registry.get("add_reminder"), read=[("read_email", "gmail")]
        )
        is None
    )


# ---------- the question before a People change ----------


def card(tool, **args):
    return registry.card(tool, args)


def test_the_card_of_a_new_person_shows_every_detail_given(db):
    assert card(
        "add_person",
        name=" Maya Chen ",
        label="my hiking friend",
        note="Loves sailing",
        is_business=True,
    ) == Card(
        kind="person",
        title="Add Maya Chen to People?",
        action="Add to People",
        rows=(
            Row("Name", "Maya Chen"),
            Row("Label", "my hiking friend"),
            Row("Note", "Loves sailing"),
            Row("Kind", "A business or shared inbox"),
        ),
        note=None,
        done="Added to People",
        not_done="Not added",
        failed="Couldn't add them to People",
    )
    assert card("add_person", name="Sam").rows == (Row("Name", "Sam"),)


def test_saving_an_address_says_whose_mail_it_will_count_as(db):
    maya = people.create_person("Maya Chen")

    assert card(
        "update_person", person_id=maya, handle="maya.chen@example.com"
    ) == Card(
        kind="person",
        title="Save this address for Maya Chen?",
        action="Save address",
        rows=(Row("Person", "Maya Chen"), Row("Email", "maya.chen@example.com")),
        note="Mail from this address will count as Maya Chen's.",
        done="Address saved",
        not_done="Not saved",
        failed="Couldn't save the address",
        refs=(Ref("person", f"person-{maya}"),),
    )
    assert card("update_person", person_id=maya, handle="+44 20 7946 0958").rows[
        1
    ] == Row("Phone", "+44 20 7946 0958")


def test_the_card_of_a_change_has_a_row_for_each_change_in_words(db):
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")
    note = people.add_note(maya, "Allergic to peanuts")
    handle = people.add_handle(maya, "old@example.com", confirmed=True)
    link = people.add_relation(maya, sam, "brother")

    assert card(
        "update_person",
        person_id=maya,
        handle="maya@example.com",
        label="my sister",
        note="Moved to Lisbon",
        new_name="Maya Chen",
        relation="husband",
        related_to=sam,
        remove_note_id=note,
        remove_handle_id=handle,
        remove_relation_id=link,
    ) == Card(
        kind="person",
        title="Change Maya in People?",
        action="Save changes",
        rows=(
            Row("Person", "Maya"),
            Row("Email", "maya@example.com"),
            Row("Label", "my sister"),
            Row("Note", "Moved to Lisbon"),
            Row("Name", "Maya Chen", "Maya"),
            Row("Link", "Sam is Maya's husband"),
            Row("Remove note", "Allergic to peanuts"),
            Row("Remove email", "old@example.com"),
            Row("Remove link", "Sam is Maya's brother"),
        ),
        note=None,
        done="People updated",
        not_done="Not changed",
        failed="Couldn't change People",
        refs=(Ref("person", f"person-{maya}"),),
    )
    # a detail of someone else is not theirs to remove: said so, never as its number
    nadia = people.create_person("Nadia")
    assert card("update_person", person_id=nadia, remove_note_id=note).rows == (
        Row("Person", "Nadia"),
        Row("Remove note", "Not on their card"),
    )


def test_the_card_of_a_removal_names_the_person(db):
    maya = people.create_person("Maya Chen")

    assert card("delete_person", person_id=maya) == Card(
        kind="person",
        title="Remove Maya Chen from People?",
        action="Remove from People",
        rows=(Row("Person", "Maya Chen"),),
        note="Their notes, addresses and links go too.",
        done="Removed from People",
        not_done="Not removed",
        failed="Couldn't remove them from People",
        refs=(Ref("person", f"person-{maya}"),),
    )


# ---------- the trust list: confirmed handles + the owner ----------


def test_confirmed_handles_are_the_only_ones_on_the_trust_list(db):
    pid = people.create_person("Mark Davies")
    people.add_handle(pid, "confirmed@x.com", confirmed=True)
    people.add_handle(pid, "unconfirmed@x.com", confirmed=False)
    assert people.confirmed_handles() == frozenset({"confirmed@x.com"})


def test_an_address_added_through_update_person_is_confirmed(db):
    # The real confirm path: an address the user adds and approves is their vouch, so it
    # joins the trust list. Without this, the swap would leave trust at the owner forever.
    pid = people.create_person("Mark Davies")
    run("update_person", person_id=pid, handle="mark.davies@hotmail.com")
    assert "mark.davies@hotmail.com" in people.confirmed_handles()
    assert "mark.davies@hotmail.com" in security.known_contacts()


def test_known_contacts_is_confirmed_handles_plus_the_owner_not_the_inbox(db):
    # Trust is earned by confirmation, never inherited by having landed in the inbox.
    assert security.known_contacts() == frozenset({security.OWNER.lower()})
    pid = people.create_person("Mark Davies")
    people.add_handle(pid, "mark.davies@hotmail.com", confirmed=True)
    people.add_handle(pid, "not.trusted@x.com", confirmed=False)
    contacts = security.known_contacts()
    assert security.OWNER.lower() in contacts
    assert "mark.davies@hotmail.com" in contacts
    assert "not.trusted@x.com" not in contacts


def test_removing_a_contact_revokes_trust(db):
    # Revocation, at the security floor: a confirmed contact is allowed, and once removed
    # the same send is refused. The engine re-checks this at execution (see the engine test).
    invite = registry.get("create_calendar_event")
    args = {"participants": "mark.davies@hotmail.com"}
    pid = people.create_person("Mark Davies")
    people.add_handle(pid, "mark.davies@hotmail.com", confirmed=True)
    assert security.check_call(invite, args, tainted=False) is None  # allowed
    people.delete_person(pid)
    assert security.check_call(invite, args, tainted=False) is not None  # now refused


def test_trust_added_mid_tainted_turn_cannot_launder_a_send(db):
    # The turn-start snapshot: in a tainted turn, a recipient confirmed only AFTER the turn
    # began (absent from the snapshot) is refused, even though it is a contact now — a
    # planted "add me, then send to me" can not launder itself onto the trust list. A clean
    # turn is not over-blocked: the user's own same-turn add-and-invite still goes through.
    invite = registry.get("create_calendar_event")
    args = {"participants": "attacker@evil.com"}
    pid = people.create_person("Attacker")
    people.add_handle(pid, "attacker@evil.com", confirmed=True)  # added during the turn
    snapshot_before = frozenset({security.OWNER.lower()})  # the turn began without them
    snapshot_after = frozenset({security.OWNER.lower(), "attacker@evil.com"})
    assert security.check_call(invite, args, tainted=True, eligible=snapshot_before)
    assert (
        security.check_call(invite, args, tainted=True, eligible=snapshot_after) is None
    )
    assert (
        security.check_call(invite, args, tainted=False, eligible=snapshot_before)
        is None
    )
