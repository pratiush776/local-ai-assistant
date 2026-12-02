"""People — Phase 1 commit 1: identity resolution and the four tools (find_people,
add_person, update_person, delete_person), plus a person's mail and meetings reached by
their address through the existing search tools.

Deterministic: no model, no network; a fresh in-memory database per test. The approval
flow (a write asks before it runs) is the engine's — here the tools are run directly, as
the other tool suites do.
"""

import pytest

from assistant.agent import security
from assistant.people import store as people
from assistant.tools import registry, store


@pytest.fixture
def db():
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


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


def test_search_emails_by_address_finds_a_persons_mail(db):
    text, failed = run("search_emails", query="mark.davies@hotmail.com")
    assert not failed
    assert "[18]" in text and "[19]" in text and "[20]" in text


def test_find_event_by_participant_address_finds_meetings(db):
    text, failed = run("find_event", title="mark.johnson@bluesparrowtech.com")
    assert not failed and "#1" in text and "#7" in text


# ---------- the trust-change warning floor ----------


def test_a_people_write_after_outside_text_earns_the_trust_warning():
    # A People write changes who the user trusts, so in a turn that read a stranger's text
    # it must carry the warning banner (a planted line could try to add itself as trusted);
    # in a clean turn it does not. A plain look-up (find_people) never warns.
    for name in ("add_person", "update_person", "delete_person"):
        tool = registry.get(name)
        assert security.taint_warning(tool, tainted=True) is not None, name
        assert security.taint_warning(tool, tainted=False) is None, name
    assert security.taint_warning(registry.get("find_people"), tainted=True) is None
