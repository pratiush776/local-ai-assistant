"""People — Phase 3, increment 1: the keyword half of find_people.

A find_people query that matches nobody by name/label/handle falls back to searching note
TEXT, so "who do I know who restores boats?" surfaces the person whose notes fit. The index
is kept in sync by triggers (a removed note leaves no orphan, through either raw-SQL delete
path), only content words search (a function-word-only query abstains rather than returning
everyone), and an exact identity match is never diluted by a note that merely mentions the
name. Semantic (paraphrase) matching is a later increment.

Deterministic: no model, no embedder, a fresh in-memory database per test.
"""

import pytest

from assistant.people import store as people
from assistant.tools import registry, store


@pytest.fixture
def db():
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


def _fts_rows(conn) -> set[int]:
    return {r[0] for r in conn.execute("SELECT rowid FROM note_fts")}


# ---------- the description-search half ----------


def test_a_person_is_found_by_the_content_of_a_note(db):
    dana = people.create_person("Dana Okafor")
    people.add_note(dana, "Restores vintage motorcycles on weekends.")

    # A query that matches nobody by NAME falls back to note content.
    out, _ = run("find_people", query="who restores motorcycles")
    assert "Dana Okafor" in out and f"#{dana}" in out

    # The store call directly, for the ranking contract.
    hits = people.search_notes("vintage motorcycles")
    assert [pid for pid, _nid, _t, _s in hits] == [dana]


def test_an_exact_identity_match_is_not_diluted_by_a_note_that_mentions_the_name(db):
    mark = people.create_person("Mark Davies")
    nadia = people.create_person("Nadia")
    people.add_note(nadia, "Met Mark Davies at the hiking club.")

    out, _ = run("find_people", query="Mark Davies")
    # The exact single-card output, unchanged — Nadia's note is never considered.
    assert out.startswith(f"#{mark} Mark Davies")
    assert "Nadia" not in out
    assert "people match" not in out  # not turned into a disambiguation list


# ---------- the index stays in sync through every delete path ----------


def test_a_removed_note_leaves_no_orphan_in_the_index(db):
    # (1) delete_person — a raw-SQL delete that never calls add_note.
    alex = people.create_person("Alex")
    people.add_note(alex, "keeps bees")
    assert people.search_notes("bees")
    people.delete_person(alex)
    assert people.search_notes("bees") == []
    with store.connect() as conn:
        assert _fts_rows(conn) == set()

    # (2) remove_note_id — the raw-SQL delete inside update_person.
    robin = people.create_person("Robin")
    nid = people.add_note(robin, "throws pottery")
    assert people.search_notes("pottery")
    run("update_person", person_id=robin, remove_note_id=nid)
    assert people.search_notes("pottery") == []
    with store.connect() as conn:
        assert nid not in _fts_rows(conn)


def test_a_superseded_note_does_not_answer(db):
    sam = people.create_person("Sam")
    nid = people.add_note(sam, "allergic to peanuts")
    assert people.search_notes("peanuts")
    with store.connect() as conn:  # a correction supersedes the paragraph
        conn.execute("UPDATE note SET superseded_by=? WHERE id=?", (nid, nid))
    assert people.search_notes("peanuts") == []  # only current notes answer


# ---------- abstention / robustness ----------


def test_a_function_word_query_abstains_and_a_content_word_does_not_match_everyone(db):
    for name, note in [
        ("Ann", "climbs rocks"),
        ("Ben", "bakes bread"),
        ("Cal", "paints"),
    ]:
        people.add_note(people.create_person(name), note)

    assert people.search_notes("who are they") == []  # only function words → abstain
    out, _ = run("find_people", query="who are they")
    assert out.startswith("No saved person matches")

    hits = people.search_notes(
        "climbs"
    )  # one content word → only the one note, not all
    assert [people.display_name(pid) for pid, *_ in hits] == ["Ann"]


def test_a_query_with_no_word_tokens_does_not_raise(db):
    people.add_note(people.create_person("X"), "sails boats")
    assert people.search_notes("!!!") == []
    assert people.search_notes("") == []
