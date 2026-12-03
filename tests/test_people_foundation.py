"""People foundation (Phase 0): the store schema and the calendar resolution filter.

Deterministic — no model, no network. The schema tests use a fresh in-memory database; the
filter tests read the seeded persona calendar, whose ground truth the two-Marks walkthrough
rests on: Mark Johnson is a participant of events 1 and 7. (A person's mail by address is
the Gmail double's search: tests/gmail_double/ and tests/test_people_tools.py.)
"""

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
