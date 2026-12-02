"""The People tables (SQLite, in the application database alongside events/reminders/drafts).

Six person-owned shapes, all additive and idempotent (`CREATE TABLE IF NOT EXISTS`), created
inside `tools.store.init_db` so the app database and every isolated test database get them the
same way. Ids are never reused.

- `person`        a stable id + display name; a name alone creates someone (no handle needed).
- `person_name`   the lookup keys — aliases ("Mark Davies") and your labels ("mom", "my dentist");
                  several per person.
- `handle`        emails/phones, each its own row with its own `confirmed` flag. The confirmed
                  handles ARE the trust list (Phase 1 swaps the allowlist onto them).
- `note`          the profile, as individually editable paragraphs; `superseded_by` NULL == current,
                  so a correction supersedes one paragraph and only current notes answer.
- `relation`      one directed row between two people with a free-text label (no type enum);
                  traversed from both ends and phrased from the stored direction (Phase 2).
- `proposal`      binds every assistant-initiated add/enrichment to a durable id; a replay returns
                  its prior outcome, and a `void` tombstone persists after removal so an old
                  proposal can never re-add (Phase 1).

The keyword/semantic indexes over notes are derived and are built in the search phase (Phase 3),
not here — this module lays only the base tables the store and the two-Marks walkthrough need.
"""

import sqlite3

# Ids are INTEGER PRIMARY KEY AUTOINCREMENT: SQLite then never reuses one, even after a
# delete (a removed person's id can never come back on someone else), and they read as
# '#id' like events and reminders.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS person (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name TEXT NOT NULL,
    is_business INTEGER NOT NULL DEFAULT 0,
    created     TEXT,
    updated     TEXT
);
CREATE TABLE IF NOT EXISTS person_name (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    text      TEXT NOT NULL,
    kind      TEXT NOT NULL DEFAULT 'alias'   -- 'alias' | 'label'
);
CREATE TABLE IF NOT EXISTS handle (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id  INTEGER NOT NULL,
    kind       TEXT NOT NULL,                 -- 'email' | 'phone'
    original   TEXT NOT NULL,
    lookup_key TEXT NOT NULL,                 -- normalised for exact lookup/trust
    confirmed  INTEGER NOT NULL DEFAULT 0,
    source     TEXT,
    added      TEXT
);
CREATE TABLE IF NOT EXISTS note (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id    INTEGER NOT NULL,
    text         TEXT NOT NULL,
    source       TEXT,
    added        TEXT,
    superseded_by INTEGER                     -- NULL == current
);
CREATE TABLE IF NOT EXISTS relation (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    from_person_id INTEGER NOT NULL,
    to_person_id   INTEGER NOT NULL,
    label          TEXT NOT NULL,             -- free text; no type enum
    source         TEXT,
    added          TEXT
);
CREATE TABLE IF NOT EXISTS proposal (
    id      TEXT PRIMARY KEY,                 -- durable; a replay returns the prior outcome
    kind    TEXT NOT NULL,
    payload TEXT,
    state   TEXT NOT NULL DEFAULT 'pending',  -- 'pending'|'accepted'|'declined'|'void'
    outcome TEXT,
    created TEXT,
    updated TEXT
);
CREATE INDEX IF NOT EXISTS idx_person_name_person ON person_name(person_id);
CREATE INDEX IF NOT EXISTS idx_person_name_text   ON person_name(text);
CREATE INDEX IF NOT EXISTS idx_handle_person      ON handle(person_id);
CREATE INDEX IF NOT EXISTS idx_handle_key         ON handle(lookup_key);
CREATE INDEX IF NOT EXISTS idx_note_person        ON note(person_id);
CREATE INDEX IF NOT EXISTS idx_relation_from      ON relation(from_person_id);
CREATE INDEX IF NOT EXISTS idx_relation_to        ON relation(to_person_id);
"""

# The tables this module owns — for the schema test and for a rebuild check.
TABLES = ("person", "person_name", "handle", "note", "relation", "proposal")


def create(conn: sqlite3.Connection) -> None:
    """Create the People tables and indexes on `conn` (idempotent)."""
    conn.executescript(_SCHEMA)
