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
                  proposal can never re-add. The id is a STABLE key — a hash of the source thread
                  and the verbatim evidence quote, NOT the model's wording — so a re-harvest that
                  rewords the same fact lands on the same row. `person_id` is a plain column (never
                  in the key): removal voids a person's pending asks by it, and the key still finds
                  its own tombstone after the person — and their id — are gone (Phase 1 / Phase 5).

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
    superseded_by INTEGER,                    -- NULL == current
    embedding    BLOB                         -- the note vector (nomic, float32); NULL when
                                              -- the embedder was unavailable at write time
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
    id        TEXT PRIMARY KEY,               -- stable key: hash(source + verbatim evidence)
    kind      TEXT NOT NULL,
    person_id INTEGER,                        -- the subject when resolved, else NULL; a column,
                                              -- never in the key, so a tombstone outlives the person
    source    TEXT,                           -- provenance: the thread the fact was harvested from
    payload   TEXT,
    state     TEXT NOT NULL DEFAULT 'pending',  -- 'pending'|'accepted'|'declined'|'void'
    outcome   TEXT,
    created   TEXT,
    updated   TEXT
);
CREATE INDEX IF NOT EXISTS idx_person_name_person ON person_name(person_id);
CREATE INDEX IF NOT EXISTS idx_person_name_text   ON person_name(text);
CREATE INDEX IF NOT EXISTS idx_handle_person      ON handle(person_id);
CREATE INDEX IF NOT EXISTS idx_handle_key         ON handle(lookup_key);
CREATE INDEX IF NOT EXISTS idx_note_person        ON note(person_id);
CREATE INDEX IF NOT EXISTS idx_relation_from      ON relation(from_person_id);
CREATE INDEX IF NOT EXISTS idx_relation_to        ON relation(to_person_id);

-- Phase 3: a keyword index over note text (the description-search half of find_people).
-- Kept in sync by TRIGGERS on `note`, so it stays correct through every write path —
-- including the raw-SQL deletes in delete_person and the remove_note_id branch, which
-- never call the store's add_note. (The semantic lane is added in a later increment;
-- superseded notes are filtered at query time, not deleted, so they keep their row here.)
CREATE VIRTUAL TABLE IF NOT EXISTS note_fts USING fts5(text, tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS note_fts_ai AFTER INSERT ON note BEGIN
    INSERT INTO note_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS note_fts_ad AFTER DELETE ON note BEGIN
    DELETE FROM note_fts WHERE rowid = old.id;
END;
CREATE TRIGGER IF NOT EXISTS note_fts_au AFTER UPDATE ON note BEGIN
    DELETE FROM note_fts WHERE rowid = old.id;
    INSERT INTO note_fts(rowid, text) VALUES (new.id, new.text);
END;
"""

# The base tables this module owns — for the schema test and a rebuild check. `note_fts`
# (and its FTS5 shadow tables) is a derived index, not a base table, so it is not listed.
TABLES = ("person", "person_name", "handle", "note", "relation", "proposal")


def create(conn: sqlite3.Connection) -> None:
    """Create the People tables, indexes and the note keyword index on `conn` (idempotent).
    Backfill `note_fts` for any note that predates the index, so a rebuild on an existing
    database reproduces every searchable row (a fresh database makes this a no-op)."""
    conn.executescript(_SCHEMA)
    # Additive migration for a note table created before the semantic lane (Phase 3 inc 2):
    # the vector column. Existing rows keep NULL (keyword-searchable) until re-embedded.
    if "embedding" not in {r[1] for r in conn.execute("PRAGMA table_info(note)")}:
        conn.execute("ALTER TABLE note ADD COLUMN embedding BLOB")
    # Additive migration for a proposal table created before the harvest-consent ledger
    # (Phase 5 inc 1): the subject and provenance columns. The key (id) is unchanged, so a
    # pre-existing tombstone still blocks a replay; existing rows keep NULL for both.
    proposal_cols = {r[1] for r in conn.execute("PRAGMA table_info(proposal)")}
    if "person_id" not in proposal_cols:
        conn.execute("ALTER TABLE proposal ADD COLUMN person_id INTEGER")
    if "source" not in proposal_cols:
        conn.execute("ALTER TABLE proposal ADD COLUMN source TEXT")
    # The index on a column added above is made after it, not in the script: on a
    # database whose proposal table predates the column, the script would stop at this
    # index ("no such column: person_id") before the column could be added, and every
    # tool sets the database up before it runs.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_proposal_person ON proposal(person_id)"
    )
    conn.execute(
        "INSERT INTO note_fts(rowid, text) "
        "SELECT id, text FROM note WHERE id NOT IN (SELECT rowid FROM note_fts)"
    )
