"""People — Phase 2: relationships.

One directed link between two people with a free-text label (no type enum), read from both
ends in its STORED direction — we never synthesise an inverse ('husband' is not turned into
'wife'). Set and removed through `update_person` (by id, resolve-first), cleared when either
person is deleted.

Deterministic: no model, a fresh in-memory database per test. The cross-synonym bridge —
asking 'husband' and reaching a stored 'spouse' — is deliberately NOT here: that is a Phase 3
concern (the model reads the stored label off the card and bridges it, measured in RUN 3).
These tests pin only the exact, stored wording.
"""

import pytest

from assistant.people import store as people
from assistant.tools import people as people_tools
from assistant.tools import registry, store
from assistant.tools.tool import Row


@pytest.fixture
def db():
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


# ---------- traversal from both ends ----------


def test_a_relation_reads_from_both_ends_in_its_stored_direction(db):
    # An ASYMMETRIC label ('manager'), so a direction flip would be visible: the stored row
    # means "Dana is Priya's manager", which must NOT read as "Priya is Dana's manager".
    priya = people.create_person("Priya")
    dana = people.create_person("Dana")
    people.add_relation(priya, dana, "manager")

    from_priya = people.relations_of(priya)
    from_dana = people.relations_of(dana)
    # One directed row, reached from either end, the direction preserved.
    assert len(from_priya) == len(from_dana) == 1
    assert (from_priya[0]["from_id"], from_priya[0]["to_id"]) == (priya, dana)
    assert from_priya == from_dana  # literally the same single row from both sides

    # Phrased relative to whose card it shows on, always in the stored direction.
    assert "manager: Dana" in run("find_people", query="Priya")[0]
    assert "Priya's manager" in run("find_people", query="Dana")[0]


def test_removing_a_person_removes_the_link_but_keeps_the_other_and_their_notes(db):
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")
    people.add_relation(maya, sam, "spouse")
    people.add_note(sam, "likes sailing")

    people.delete_person(maya)

    assert people.get(maya) is None  # Maya is gone
    sam_card = people.get(sam)
    assert sam_card is not None  # Sam is not
    assert [n["text"] for n in sam_card["notes"]] == ["likes sailing"]  # notes intact
    assert people.relations_of(sam) == []  # the link left with Maya
    assert sam_card["relations"] == []


# ---------- set and remove through the tool ----------


def test_the_tool_records_a_relation_in_the_stored_direction(db):
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")

    _, failed = run("update_person", person_id=maya, relation="husband", related_to=sam)
    assert not failed
    links = people.relations_of(maya)
    assert len(links) == 1
    assert (links[0]["from_id"], links[0]["to_id"], links[0]["label"]) == (
        maya,
        sam,
        "husband",
    )
    assert "husband: Sam" in run("find_people", query="Maya")[0]


def test_the_card_of_a_link_is_a_full_sentence_with_both_names(db):
    # Guards the positional thread through _card_update: a relation-only change must not
    # fall through to "nothing to change", and the card must name both people so the user
    # can catch a flipped direction.
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")
    card = people_tools._card_update(
        {"person_id": maya, "relation": "husband", "related_to": sam}
    )
    assert card.title == "Change Maya in People?"
    assert card.rows == (Row("Person", "Maya"), Row("Link", "Sam is Maya's husband"))


def test_a_link_is_removed_by_id_and_only_from_a_person_it_touches(db):
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")
    nadia = people.create_person("Nadia")
    rid = people.add_relation(maya, sam, "spouse")

    # A removal aimed from an unrelated person cannot reach the link.
    run("update_person", person_id=nadia, remove_relation_id=rid)
    assert len(people.relations_of(maya)) == 1

    _, failed = run("update_person", person_id=maya, remove_relation_id=rid)
    assert not failed
    assert people.relations_of(maya) == []


# ---------- guards ----------


def test_a_relation_needs_both_a_label_and_an_existing_target(db):
    maya = people.create_person("Maya")
    sam = people.create_person("Sam")

    assert run("update_person", person_id=maya, relation="husband")[1]  # no related_to
    assert run("update_person", person_id=maya, related_to=sam)[1]  # no label
    missing = run("update_person", person_id=maya, relation="x", related_to=9999)
    assert missing[1]  # the target person does not exist


def test_a_person_cannot_be_linked_to_themselves(db):
    maya = people.create_person("Maya")
    out, failed = run("update_person", person_id=maya, relation="twin", related_to=maya)
    assert failed and "themselves" in out
