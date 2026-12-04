"""People foundation (Phase 0): the store schema and the calendar resolution filter.

Deterministic — no model, no network. The schema tests use a fresh in-memory database; the
filter tests read the seeded persona calendar, whose ground truth the two-Marks walkthrough
rests on: Mark Johnson is a participant of events 1 and 7. (A person's mail by address is
the Gmail double's search: tests/gmail_double/ and tests/test_people_tools.py.)
"""

import sqlite3

from assistant.people import schema
from assistant.tools import calendar, store

# ---------- schema ----------


def _tables(conn):
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def test_init_creates_the_people_tables():
    with store.temporary_database() as conn:
        assert set(schema.TABLES) <= _tables(conn)


def test_create_is_idempotent():
    with store.temporary_database() as conn:
        schema.create(conn)  # a second call must not raise and must leave the tables
        assert set(schema.TABLES) <= _tables(conn)


# The People tables as the first version made them: `proposal` before the
# harvest-consent ledger gave it a subject and a provenance, `note` before its vector.
_FIRST_SHAPE = """
CREATE TABLE note (
    id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL,
    text TEXT NOT NULL, source TEXT, added TEXT, superseded_by INTEGER
);
CREATE TABLE proposal (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT,
    state TEXT NOT NULL DEFAULT 'pending', outcome TEXT, created TEXT, updated TEXT
);
INSERT INTO note (person_id, text) VALUES (1, 'My hiking friend.');
INSERT INTO proposal (id, kind, state) VALUES ('an-old-key', 'note', 'void');
"""


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_create_brings_a_database_of_the_first_shape_up_to_date():
    """A database that already has People tables of an earlier shape (the owner's own)
    is upgraded in place: the new columns, the index on one of them, and the keyword
    index over the notes it holds. What it held is kept."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(_FIRST_SHAPE)

    schema.create(conn)
    schema.create(conn)  # and it stays idempotent

    assert {"person_id", "source"} <= _columns(conn, "proposal")
    assert "embedding" in _columns(conn, "note")
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(proposal)")}
    assert "idx_proposal_person" in indexes
    kept = conn.execute("SELECT id, state, person_id FROM proposal").fetchall()
    assert kept == [("an-old-key", "void", None)]  # the tombstone still blocks a replay
    found = conn.execute(
        "SELECT text FROM note_fts WHERE note_fts MATCH 'hiking'"
    ).fetchall()
    assert found == [("My hiking friend.",)]


def test_person_handle_note_round_trip():
    with store.temporary_database() as conn:
        pid = conn.execute(
            "INSERT INTO person (display_name) VALUES ('Mark Davies')"
        ).lastrowid
        conn.execute(
            "INSERT INTO handle (person_id, kind, original, lookup_key, confirmed) "
            "VALUES (?, 'email', 'mark.davies@hotmail.com', "
            "'mark.davies@hotmail.com', 1)",
            (pid,),
        )
        conn.execute(
            "INSERT INTO note (person_id, text) VALUES (?, 'My hiking friend.')", (pid,)
        )
        name = conn.execute(
            "SELECT display_name FROM person WHERE id=?", (pid,)
        ).fetchone()[0]
        confirmed = conn.execute(
            "SELECT confirmed FROM handle WHERE person_id=?", (pid,)
        ).fetchone()[0]
        note = conn.execute(
            "SELECT text FROM note WHERE person_id=? AND superseded_by IS NULL", (pid,)
        ).fetchone()[0]
    assert (name, confirmed, note) == ("Mark Davies", 1, "My hiking friend.")


# ---------- calendar: a person's meetings by participant ----------


def test_events_with_participant_finds_a_persons_meetings():
    with store.temporary_database():
        ids = {
            str(r["id"])
            for r in calendar.events_with_participant(
                "mark.johnson@bluesparrowtech.com"
            )
        }
    assert ids == {"1", "7"}
