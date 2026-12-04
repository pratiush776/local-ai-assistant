"""People — Phase 4 backend readiness: the read/write API the People view is built on.

A directory (list_people + count_people), paginated note history (notes_of + note_count),
the correction path (supersede_note — only the correction answers, the history is kept), and
scoped edit functions (rename, remove_name/handle/note) so the frontend calls the store, not
raw SQL. Deterministic; a fresh in-memory database per test, the embedder stubbed so writes
stay fast.
"""

import numpy as np
import pytest

from assistant.knowledge import rag
from assistant.people import store as people
from assistant.tools import store


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(rag, "embed", lambda texts, *a, **k: np.zeros((len(texts), 4)))
    with store.temporary_database() as conn:
        yield conn


# ---------- directory ----------


def test_list_people_is_a_paginated_case_insensitive_directory(db):
    for name in ["Zoe", "amy", "Mo"]:
        people.create_person(name)
    assert people.count_people() == 3
    page = people.list_people(limit=2, offset=0)
    assert [p["display_name"] for p in page] == ["amy", "Mo"]  # alphabetical, NOCASE
    assert [p["display_name"] for p in people.list_people(limit=2, offset=2)] == ["Zoe"]


def test_a_directory_row_summarises_the_person(db):
    pid = people.create_person("Dana", labels=("my hiking friend",))
    people.add_handle(pid, "dana@x.com")
    people.add_note(pid, "likes boats")
    people.add_note(pid, "keeps bees")
    (row,) = people.list_people()
    assert row["labels"] == ["my hiking friend"]
    assert row["handle_count"] == 1 and row["note_count"] == 2
    assert row["is_business"] is False


# ---------- paginated notes + history ----------


def test_notes_are_paginated_newest_first(db):
    pid = people.create_person("Sam")
    for i in range(5):
        people.add_note(pid, f"note {i}")
    assert people.note_count(pid) == 5
    assert [n["text"] for n in people.notes_of(pid, limit=2)] == ["note 4", "note 3"]


def test_a_correction_supersedes_a_note_keeping_history(db):
    pid = people.create_person("Sam")
    old = people.add_note(pid, "allergic to peanuts")
    new = people.supersede_note(old, pid, "allergic to tree nuts, not peanuts")

    assert new is not None
    assert [n["text"] for n in people.notes_of(pid)] == [
        "allergic to tree nuts, not peanuts"
    ]
    history = people.notes_of(pid, include_history=True)
    old_row = next(n for n in history if n["id"] == old)
    assert old_row["superseded_by"] == new  # the old note points at its correction
    assert people.note_count(pid) == 1  # current
    assert people.note_count(pid, include_history=True) == 2  # with history


def test_superseding_is_scoped_and_only_a_current_note(db):
    a = people.create_person("A")
    b = people.create_person("B")
    na = people.add_note(a, "a note")
    assert people.supersede_note(na, b, "x") is None  # not B's note
    people.supersede_note(na, a, "corrected")
    assert people.supersede_note(na, a, "again") is None  # already superseded


# ---------- scoped edits ----------


def test_scoped_removes_and_rename(db):
    pid = people.create_person("Mark")
    other = people.create_person("Other")
    hid = people.add_handle(pid, "m@x.com")
    nid = people.add_note(pid, "a note")
    name_id = people.get(pid)["names"][0]["id"]  # get() now carries name ids

    assert people.remove_handle(hid, other) is False  # scoped: not Other's
    assert people.remove_handle(hid, pid) is True
    assert people.remove_note(nid, pid) is True
    assert people.remove_name(name_id, pid) is True
    assert people.rename(pid, "Mark Davies") is True
    assert people.get(pid)["display_name"] == "Mark Davies"


def test_get_exposes_name_ids_for_editing(db):
    pid = people.create_person("Dana", labels=("mom",))
    names = people.get(pid)["names"]
    assert all("id" in n for n in names)
    assert {n["kind"] for n in names} == {"alias", "label"}
