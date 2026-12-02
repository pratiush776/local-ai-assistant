"""People foundation (Phase 0): the store schema and the mail/calendar resolution filters.

Deterministic — no model, no network. The schema tests use a fresh in-memory database; the
filter tests read the real persona fixtures (inbox.json and the seeded persona calendar),
whose ground truths the two-Marks walkthrough rests on: Mark Davies's address is on mail
18–20 (its headers, not the body), and Mark Johnson is a participant of events 1 and 7.
"""

from assistant.people import schema
from assistant.tools import calendar, mail, store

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


# ---------- mail: a person's correspondence by address ----------


def test_messages_with_finds_a_persons_mail_by_address():
    ids = {str(e["id"]) for e in mail.messages_with("mark.davies@hotmail.com")}
    assert ids == {"18", "19", "20"}  # sender of 18 and 20, recipient of 19


def test_messages_with_is_exact_not_substring():
    # a domain fragment is not a full address: it must match nobody
    assert mail.messages_with("hotmail.com") == []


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
