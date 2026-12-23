"""People — the data access and identity resolution over the tables in `people.schema`.

Everything is the assistant's own curated data (names, labels, handles, notes), so reading
it never brings in stranger-written text. Resolution is deterministic: an exact handle, an
exact or token/substring name match. A query may resolve to zero, one or several people;
an action that must act on one (invite, draft-to) resolves and disambiguates before the
card, while a question may list several. Confirmed handles are the trust list the security
floors read (`confirmed_handles`); a handle is confirmed only by an approved user write.
"""

import hashlib
import json
import logging
import re
import sqlite3

import httpx
import numpy as np

from assistant import clock
from assistant.spaces import store as spaces
from assistant.tools import store

log = logging.getLogger(__name__)

# ---------- normalisation ----------


def norm_name(text: str) -> str:
    """A name/label folded for lookup: lower-cased, outer and inner runs of space cut."""
    return re.sub(r"\s+", " ", str(text).strip().lower())


def _tokens(text: str) -> set[str]:
    return set(norm_name(text).split())


def looks_like_handle(query: str) -> bool:
    """Whether `query` is an address to resolve by handle rather than by name."""
    q = query.strip()
    return "@" in q or bool(re.fullmatch(r"[+()\-.\s0-9]{7,}", q))


def norm_handle(kind: str, original: str) -> str:
    """The lookup key for a handle: an email lower-cased; a phone reduced to its digits."""
    if kind == "phone":
        return re.sub(r"\D", "", original)
    return str(original).strip().lower()


# ---------- note embeddings (the semantic lane) ----------

_EMBED_DOC = "search_document"
_EMBED_QUERY = "search_query"
# Cosine-distance gate for the vector lane, MEASURED against real nomic on People-note
# query/note pairs (2026-12-02): related pairs 0.31–0.49, clearly-unrelated 0.53–0.65
# ("who is Einstein" vs a boat note = 0.65). 0.50 keeps every real match (recall-favouring,
# like memory's recall cutoff and rag's rerank threshold) and rejects the clearly-unrelated,
# so a random query still abstains. It is NOT a clean precision cutoff — a semantically
# ADJACENT wrong pair ("food" vs a jazz note = 0.46) slips it and is caught downstream by
# RRF rank + grounded generation. RUN 3 may tune it.
_NOTE_MAX_DISTANCE = 0.50
_RRF_K = 60  # reciprocal-rank fusion constant, as the files source uses


def _embed(texts: list[str], prefix: str) -> np.ndarray | None:
    """Best-effort embedding through the shared nomic embedder. Returns None on any model or
    transport failure — embedding is enrichment, never a reason a note fails to save or a
    search fails to run. The import is lazy so the People tools' startup stays light, and it
    is the one place tests stub (`assistant.knowledge.rag.embed`)."""
    try:
        from assistant.knowledge.rag import embed
        from assistant.models.gateway import ModelServerError

        return embed(texts, prefix)
    except (httpx.HTTPError, ModelServerError) as exc:
        log.warning(
            "note embedder unavailable (%s); keyword lane only", type(exc).__name__
        )
        return None


def _embed_note(text: str) -> bytes | None:
    """One note's stored vector as float32 bytes, or None when the embedder is unavailable
    (the note still saves, keyword-searchable)."""
    vecs = _embed([text], _EMBED_DOC)
    return None if vecs is None else np.asarray(vecs[0], dtype=np.float32).tobytes()


# ---------- writes ----------


def create_person(
    display_name: str,
    *,
    is_business: bool = False,
    labels: tuple[str, ...] = (),
    source: str | None = None,
) -> int:
    """Create a person from a name alone (no handle needed) and return their id. The
    display name is indexed as an alias; each of `labels` ("mom", "my dentist") as a label."""
    now = clock.now().isoformat()
    with store.connect() as conn:
        pid = conn.execute(
            "INSERT INTO person (display_name, is_business, created, updated) "
            "VALUES (?,?,?,?)",
            (display_name.strip(), 1 if is_business else 0, now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO person_name (person_id, text, kind) VALUES (?,?,'alias')",
            (pid, display_name.strip()),
        )
        for label in labels:
            if label.strip():
                conn.execute(
                    "INSERT INTO person_name (person_id, text, kind) VALUES (?,?,'label')",
                    (pid, label.strip()),
                )
    return pid


def add_name(person_id: int, text: str, kind: str = "alias") -> None:
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO person_name (person_id, text, kind) VALUES (?,?,?)",
            (person_id, text.strip(), kind),
        )
        _touch(conn, person_id)


def add_handle(
    person_id: int,
    original: str,
    *,
    kind: str = "email",
    confirmed: bool = False,
    source: str | None = None,
) -> int:
    """Add an email/phone to a person. `confirmed` marks it part of the trust list; the
    host sets that, never a model-supplied flag."""
    now = clock.now().isoformat()
    with store.connect() as conn:
        hid = conn.execute(
            "INSERT INTO handle (person_id, kind, original, lookup_key, confirmed, "
            "source, added) VALUES (?,?,?,?,?,?,?)",
            (
                person_id,
                kind,
                original.strip(),
                norm_handle(kind, original),
                1 if confirmed else 0,
                source,
                now,
            ),
        ).lastrowid
        _touch(conn, person_id)
    return hid


def _insert_note(
    conn: sqlite3.Connection,
    person_id: int,
    text: str,
    *,
    source: str | None,
    embedding: bytes | None,
) -> int:
    """Insert one note on an OPEN connection and touch the person — the transaction-
    composable core of `add_note`, so the harvest's silent path can write the note and its
    consent-ledger row together (one connection, no nesting). The embedding is computed by
    the caller, OUTSIDE the transaction, because it is a network call."""
    now = clock.now().isoformat()
    nid = conn.execute(
        "INSERT INTO note (person_id, text, source, added, embedding) VALUES (?,?,?,?,?)",
        (person_id, text, source, now, embedding),
    ).lastrowid
    _touch(conn, person_id)
    return nid


def add_note(person_id: int, text: str, *, source: str | None = None) -> int:
    text = text.strip()
    embedding = _embed_note(text)  # best-effort; None keeps the note keyword-only
    with store.connect() as conn:
        return _insert_note(conn, person_id, text, source=source, embedding=embedding)


def supersede_note(note_id: int, person_id: int, new_text: str) -> int | None:
    """Correct a note: add `new_text` as the current note and point the old one's
    `superseded_by` at it, so only the correction answers while the history is kept (the
    view can show the chain). Scoped to `person_id`. Returns the new note's id, or None when
    no such current note belongs to them."""
    with store.connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM note WHERE id=? AND person_id=? AND superseded_by IS NULL",
            (note_id, person_id),
        ).fetchone()
        if row is None:
            return None
    new_id = add_note(person_id, new_text)  # its own connection + embedding
    with store.connect() as conn:
        conn.execute(
            "UPDATE note SET superseded_by=? WHERE id=? AND person_id=?",
            (new_id, note_id, person_id),
        )
        _touch(conn, person_id)
    return new_id


def remove_note(note_id: int, person_id: int) -> bool:
    """Delete a note outright (not a correction — that is `supersede_note`). Scoped to the
    person, so an id from another card cannot reach across. False if no such note."""
    with store.connect() as conn:
        cur = conn.execute(
            "DELETE FROM note WHERE id=? AND person_id=?", (note_id, person_id)
        )
        if cur.rowcount:
            _touch(conn, person_id)
        return cur.rowcount > 0


def remove_handle(handle_id: int, person_id: int) -> bool:
    """Remove an email/phone from a person (scoped). A confirmed handle leaving here drops
    off the trust list the security floors read. False if no such handle."""
    with store.connect() as conn:
        cur = conn.execute(
            "DELETE FROM handle WHERE id=? AND person_id=?", (handle_id, person_id)
        )
        if cur.rowcount:
            _touch(conn, person_id)
        return cur.rowcount > 0


def remove_name(name_id: int, person_id: int) -> bool:
    """Remove one alias/label (scoped). The display name is kept as its own column, so a
    person always keeps a name even if every person_name row is removed. False if none."""
    with store.connect() as conn:
        cur = conn.execute(
            "DELETE FROM person_name WHERE id=? AND person_id=?", (name_id, person_id)
        )
        if cur.rowcount:
            _touch(conn, person_id)
        return cur.rowcount > 0


def rename(person_id: int, display_name: str) -> bool:
    """Change a person's display name (the headline). Existing aliases are unchanged; the
    caller adds the new name as an alias too if it should also resolve. False if gone."""
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE person SET display_name=?, updated=? WHERE id=?",
            (display_name.strip(), clock.now().isoformat(), person_id),
        )
        return cur.rowcount > 0


def add_relation(
    from_person_id: int,
    to_person_id: int,
    label: str,
    *,
    source: str | None = None,
) -> int:
    """Record one directed relation: `to_person` is `from_person`'s `label` (free text, no
    type enum). The row is kept in its stored direction and read from both ends — we never
    synthesise an inverse label (no 'husband' -> 'wife'). The caller resolves both people to
    ids first, so a link never silently attaches the wrong person."""
    now = clock.now().isoformat()
    with store.connect() as conn:
        rid = conn.execute(
            "INSERT INTO relation (from_person_id, to_person_id, label, source, added) "
            "VALUES (?,?,?,?,?)",
            (from_person_id, to_person_id, label.strip(), source, now),
        ).lastrowid
        _touch(conn, from_person_id)
    return rid


def remove_relation(relation_id: int, person_id: int) -> bool:
    """Drop a link, but only one that touches `person_id` — removing a detail is scoped to
    the person being edited, so an id from another card cannot reach across. False if no
    such link touches them."""
    with store.connect() as conn:
        cur = conn.execute(
            "DELETE FROM relation WHERE id=? AND (from_person_id=? OR to_person_id=?)",
            (relation_id, person_id, person_id),
        )
        if cur.rowcount:
            _touch(conn, person_id)
        return cur.rowcount > 0


# ---------- the harvest-consent ledger (Phase 5) ----------
#
# Every assistant-initiated person write — a silently added harvest note, or a proposed
# one the user approves in the Inbox — is bound to a durable row here first, so the SAME
# fact is acted on at most once however often it is re-harvested or reworded. The key is a
# hash of the SOURCE thread, the subject's NAME, and the VERBATIM evidence quote — never
# the model's essence (which rewords between harvests) and never the resolved person id
# (which is gone after a delete, so a key holding it could not find its own tombstone).

_KEY_SEP = "\x1f"  # unit separator — appears in no thread id, name or quote


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip())


def proposal_key(source: str, evidence: str, subject: str = "") -> str:
    """The durable id for one harvested fact: a hash of its source thread, the subject's
    folded name, and the verbatim evidence quote. Stable across a re-harvest that rewords
    the essence (the quote is copied verbatim); distinct for two people named in one
    sentence (the subject differs); and independent of the resolved person id, so the key
    still matches its tombstone after the person — and their id — are gone."""
    raw = _KEY_SEP.join([_fold(source), _fold(subject).lower(), _fold(evidence)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def record_proposal(
    *,
    source: str,
    evidence: str,
    kind: str,
    subject: str = "",
    person_id: int | None = None,
    payload: dict | None = None,
    state: str = "pending",
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Bind a harvested fact to its durable row, idempotently. Returns
    ``{"id", "state", "person_id", "new"}``; `new` is True only when THIS call created the
    row — the caller acts (asks, or writes the silent note) only then. A replay — the same
    key in any state, a `void` tombstone included — returns ``new=False`` with the prior
    state, so a reworded re-harvest neither re-asks a declined fact nor dupes a silent one.

    Pass `conn` to enlist in the caller's transaction: the silent path writes this row and
    the note together, so a crash cannot leave the note recorded but unbound (a duplicate
    on the next harvest) or bound but unwritten."""
    key = proposal_key(source, evidence, subject)
    now = clock.now().isoformat()
    body = json.dumps(payload) if payload is not None else None

    def _run(c: sqlite3.Connection) -> dict:
        before = c.total_changes
        c.execute(
            "INSERT OR IGNORE INTO proposal "
            "(id, kind, person_id, source, payload, state, created, updated) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (key, kind, person_id, source, body, state, now, now),
        )
        new = c.total_changes > before
        row = c.execute(
            "SELECT state, person_id FROM proposal WHERE id=?", (key,)
        ).fetchone()
        return {
            "id": key,
            "state": row["state"],
            "person_id": row["person_id"],
            "new": new,
        }

    if conn is not None:
        return _run(conn)
    with store.connect() as c:
        return _run(c)


def resolve_proposal(key: str, *, state: str, outcome: str | None = None) -> bool:
    """Move a PENDING proposal to its decided state ('accepted' | 'declined'). Only a
    pending row moves — a decided or voided row is immutable here — so a late or repeated
    decision is a no-op. Returns True when a row moved."""
    now = clock.now().isoformat()
    with store.connect() as conn:
        return (
            conn.execute(
                "UPDATE proposal SET state=?, outcome=?, updated=? "
                "WHERE id=? AND state='pending'",
                (state, outcome, now, key),
            ).rowcount
            > 0
        )


def void_proposals_for(person_id: int, conn: sqlite3.Connection | None = None) -> int:
    """Tombstone a person's still-pending asks when they are removed: an ask already
    surfaced in the Inbox can then no longer execute, and a re-harvest of the same fact
    finds a `void` row instead of re-offering it. Decided rows (accepted/declined) and a
    silent write's accepted row stay as they are — each already blocks a replay by its key.
    Returns how many were voided. Enlists in `conn` when given (delete_person's own
    transaction)."""
    now = clock.now().isoformat()

    def _run(c: sqlite3.Connection) -> int:
        return c.execute(
            "UPDATE proposal SET state='void', updated=? "
            "WHERE person_id=? AND state='pending'",
            (now, person_id),
        ).rowcount

    if conn is not None:
        return _run(conn)
    with store.connect() as c:
        return _run(c)


def proposal_state(key: str) -> dict | None:
    """One ledger row by key, or None."""
    with store.connect() as conn:
        row = conn.execute(
            "SELECT id, kind, person_id, source, payload, state, outcome, created, updated "
            "FROM proposal WHERE id=?",
            (key,),
        ).fetchone()
    return dict(row) if row else None


def proposals(
    *,
    state: str | None = None,
    person_id: int | None = None,
    since: str | None = None,
) -> list[dict]:
    """Ledger rows, newest first, optionally filtered by state, person, or created-since
    (an ISO stamp). The morning brief reads `state='accepted'` since the last brief for its
    'what I learned' list."""
    clauses: list[str] = []
    params: list = []
    if state is not None:
        clauses.append("state=?")
        params.append(state)
    if person_id is not None:
        clauses.append("person_id=?")
        params.append(person_id)
    if since is not None:
        clauses.append("created >= ?")
        params.append(since)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id, kind, person_id, source, payload, state, outcome, created, updated "
            "FROM proposal" + where + " ORDER BY created DESC, id",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def recent_silent_notes(*, since: str) -> list[dict]:
    """The notes the harvest added on its own — accepted proposals created since `since`
    (an ISO stamp) — newest first, each resolved to the person's current display name and
    the note text. The morning brief's "what I learned" reads this so every silent write is
    surfaced to the user; a proposal whose person was since deleted is dropped (no name)."""
    out: list[dict] = []
    for r in proposals(state="accepted", since=since):
        name = display_name(r["person_id"]) if r["person_id"] else None
        note = None
        if r["payload"]:
            try:
                note = json.loads(r["payload"]).get("note")
            except (ValueError, TypeError):
                note = None
        if name and note:
            out.append(
                {
                    "person": name,
                    "note": note,
                    "source": r["source"],
                    "created": r["created"],
                }
            )
    return out


def delete_proposal(key: str) -> None:
    """Remove a still-PENDING proposal row outright — only to compensate a half-made ask
    (the row recorded, the Inbox thread then failing to open), so the fact is retried
    cleanly on the next harvest rather than suppressed by an orphan row. A decided or
    voided row is left untouched (it must persist as the record of what was handled)."""
    with store.connect() as conn:
        conn.execute("DELETE FROM proposal WHERE id=? AND state='pending'", (key,))


def delete_person(person_id: int) -> None:
    """Remove a person and everything that is theirs — names, handles, notes, and the
    relations touching them. Their confirmed handles go with them, so a pending approval
    bound to one can no longer execute (the security recheck catches the revoked trust),
    and their still-pending harvest asks are voided (`void_proposals_for`), so a surfaced
    ask can no longer write and a re-harvest meets the tombstone instead of re-offering.
    Their links to the spaces they are filed in go too (`spaces.unlink`)."""
    with store.connect() as conn:
        void_proposals_for(person_id, conn)
        spaces.unlink(conn, "person", [person_id])
        conn.execute("DELETE FROM person WHERE id=?", (person_id,))
        conn.execute("DELETE FROM person_name WHERE person_id=?", (person_id,))
        conn.execute("DELETE FROM handle WHERE person_id=?", (person_id,))
        conn.execute("DELETE FROM note WHERE person_id=?", (person_id,))
        conn.execute(
            "DELETE FROM relation WHERE from_person_id=? OR to_person_id=?",
            (person_id, person_id),
        )


def _touch(conn, person_id: int) -> None:
    conn.execute(
        "UPDATE person SET updated=? WHERE id=?", (clock.now().isoformat(), person_id)
    )


# ---------- reads ----------


def exists(person_id: int) -> bool:
    with store.connect() as conn:
        return (
            conn.execute("SELECT 1 FROM person WHERE id=?", (person_id,)).fetchone()
            is not None
        )


def _relations(conn, person_id: int) -> list[dict]:
    """Every relation touching `person_id`, from either end, over the given connection (so a
    caller that is already inside a transaction does not open a second one). Each carries the
    link id, the free-text label, and both people's ids and display names; the caller phrases
    it relative to whose card it shows on. Ordered by id — the order links were added."""
    rows = conn.execute(
        "SELECT r.id, r.from_person_id, r.to_person_id, r.label, "
        "       f.display_name AS from_name, t.display_name AS to_name "
        "FROM relation r "
        "JOIN person f ON f.id = r.from_person_id "
        "JOIN person t ON t.id = r.to_person_id "
        "WHERE r.from_person_id=? OR r.to_person_id=? ORDER BY r.id",
        (person_id, person_id),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "label": r["label"],
            "from_id": r["from_person_id"],
            "from_name": r["from_name"],
            "to_id": r["to_person_id"],
            "to_name": r["to_name"],
        }
        for r in rows
    ]


def relations_of(person_id: int) -> list[dict]:
    """Every relation touching `person_id`, read from both ends (see `_relations`)."""
    with store.connect() as conn:
        return _relations(conn, person_id)


def display_name(person_id: int) -> str | None:
    """A person's display name, or None if gone — a cheap name for a sentence or a card
    without loading their whole profile."""
    with store.connect() as conn:
        row = conn.execute(
            "SELECT display_name FROM person WHERE id=?", (person_id,)
        ).fetchone()
    return row["display_name"] if row else None


def get(person_id: int) -> dict | None:
    """A person's whole card as the assistant's own data: id, display name, every name and
    label, every handle (with its confirmed flag), every current note, and the relations
    touching them (from both ends, in their stored direction). None if gone."""
    with store.connect() as conn:
        row = conn.execute(
            "SELECT id, display_name, is_business FROM person WHERE id=?", (person_id,)
        ).fetchone()
        if row is None:
            return None
        names = conn.execute(
            "SELECT id, text, kind FROM person_name WHERE person_id=? ORDER BY id",
            (person_id,),
        ).fetchall()
        handles = conn.execute(
            "SELECT id, kind, original, confirmed FROM handle WHERE person_id=? ORDER BY id",
            (person_id,),
        ).fetchall()
        notes = conn.execute(
            "SELECT id, text, source, added FROM note "
            "WHERE person_id=? AND superseded_by IS NULL ORDER BY id",
            (person_id,),
        ).fetchall()
        relations = _relations(conn, person_id)
    return {
        "id": row["id"],
        "display_name": row["display_name"],
        "is_business": bool(row["is_business"]),
        "names": [dict(n) for n in names],
        "handles": [dict(h) for h in handles],
        "notes": [dict(n) for n in notes],
        "relations": relations,
    }


def count_people() -> int:
    """How many people are saved — the total for a paginated directory."""
    with store.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM person").fetchone()[0]


def list_people(*, limit: int = 50, offset: int = 0) -> list[dict]:
    """The directory: people in display-name order, a lightweight row each (id, name,
    is_business, their labels, and how many handles / current notes they have) — enough for
    a list screen without loading every profile. Paginated; pair with `count_people()`."""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id, display_name, is_business FROM person "
            "ORDER BY display_name COLLATE NOCASE, id LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        out = []
        for r in rows:
            pid = r["id"]
            labels = [
                n["text"]
                for n in conn.execute(
                    "SELECT text FROM person_name WHERE person_id=? AND kind='label' "
                    "ORDER BY id",
                    (pid,),
                )
            ]
            handles = conn.execute(
                "SELECT COUNT(*) FROM handle WHERE person_id=?", (pid,)
            ).fetchone()[0]
            notes = conn.execute(
                "SELECT COUNT(*) FROM note WHERE person_id=? AND superseded_by IS NULL",
                (pid,),
            ).fetchone()[0]
            out.append(
                {
                    "id": pid,
                    "display_name": r["display_name"],
                    "is_business": bool(r["is_business"]),
                    "labels": labels,
                    "handle_count": handles,
                    "note_count": notes,
                }
            )
    return out


def note_count(person_id: int, *, include_history: bool = False) -> int:
    """How many notes a person has — current only, or all (for paging the note pane)."""
    with store.connect() as conn:
        if include_history:
            return conn.execute(
                "SELECT COUNT(*) FROM note WHERE person_id=?", (person_id,)
            ).fetchone()[0]
        return conn.execute(
            "SELECT COUNT(*) FROM note WHERE person_id=? AND superseded_by IS NULL",
            (person_id,),
        ).fetchone()[0]


def notes_of(
    person_id: int,
    *,
    include_history: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """A person's notes, newest first, paginated — the profile's note pane without loading
    all 800 at once. Current notes by default; `include_history=True` also returns superseded
    ones (each with its `superseded_by`), so the view can show the correction chain. Pair
    with `note_count()`."""
    with store.connect() as conn:
        if include_history:
            rows = conn.execute(
                "SELECT id, text, source, added, superseded_by FROM note "
                "WHERE person_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                (person_id, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, text, source, added, superseded_by FROM note "
                "WHERE person_id=? AND superseded_by IS NULL ORDER BY id DESC "
                "LIMIT ? OFFSET ?",
                (person_id, limit, offset),
            ).fetchall()
    return [dict(r) for r in rows]


def confirmed_handles() -> frozenset[str]:
    """Every confirmed handle's lookup_key — the trust list the security floors read
    (`security.known_contacts`). A handle is confirmed only when the user vouched for it
    (an address they added and approved through `update_person`), never silently. Returns
    an empty set when the People tables do not exist yet (a bare context that has not
    touched a tool), so trust degrades to the owner alone rather than erroring."""
    try:
        with store.connect() as conn:
            rows = conn.execute(
                "SELECT lookup_key FROM handle WHERE confirmed=1"
            ).fetchall()
    except sqlite3.OperationalError:
        return frozenset()
    return frozenset(r["lookup_key"] for r in rows)


def resolve_handle(address: str) -> int | None:
    """The person a confirmed-or-not handle belongs to, by exact normalised key, or None.
    Several people may share a handle (a shared line); the first by id is returned here and
    the caller disambiguates when it must act."""
    key = norm_handle("email" if "@" in address else "phone", address)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT person_id FROM handle WHERE lookup_key=? ORDER BY person_id LIMIT 1",
            (key,),
        ).fetchone()
    return row["person_id"] if row else None


def resolve_confirmed(address: str) -> int | None:
    """The one person a CONFIRMED handle belongs to, or None when no confirmed handle
    matches the address or more than one person shares it. The harvest floor's trust check
    — stricter than `resolve_handle`, which returns the first of several and ignores
    confirmation; a silent write must never guess which of several people a handle means."""
    key = norm_handle("email" if "@" in address else "phone", address)
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT person_id FROM handle WHERE lookup_key=? AND confirmed=1",
            (key,),
        ).fetchall()
    return rows[0]["person_id"] if len(rows) == 1 else None


def resolve_exact(name: str) -> int | None:
    """The one person whose name matches `name` exactly or by the SAME set of whole tokens,
    or None when none or several do. Stricter than `find`, which also matches a substring
    ("Sam" inside "Mark Samson") and a token subset ("Sam" inside "Sam Rivera") — either of
    which could aim a silent write at the wrong person. For the harvest floor's subject
    check only; interactive resolution still uses `find`."""
    q = norm_name(name)
    if not q:
        return None
    q_tokens = set(q.split())
    with store.connect() as conn:
        rows = conn.execute("SELECT person_id, text FROM person_name").fetchall()
    hits = {
        r["person_id"]
        for r in rows
        if norm_name(r["text"]) == q or _tokens(r["text"]) == q_tokens
    }
    return next(iter(hits)) if len(hits) == 1 else None


def find(query: str) -> list[tuple[int, str]]:
    """Resolve `query` to (person_id, why-it-matched) pairs, by id order. An address
    resolves by handle; otherwise a name/label resolves by exact, token-subset or substring
    match. Zero, one or several — the caller disambiguates for an action."""
    q = norm_name(query)
    if not q:
        return []
    with store.connect() as conn:
        if looks_like_handle(query):
            key = norm_handle("email" if "@" in query else "phone", query)
            rows = conn.execute(
                "SELECT DISTINCT person_id FROM handle WHERE lookup_key=? "
                "ORDER BY person_id",
                (key,),
            ).fetchall()
            return [(r["person_id"], f"handle {query.strip()}") for r in rows]
        names = conn.execute(
            "SELECT person_id, text FROM person_name ORDER BY person_id, id"
        ).fetchall()
    q_tokens = set(q.split())
    hits: dict[int, str] = {}
    for r in names:
        name = r["text"]
        n = norm_name(name)
        if n == q or q_tokens <= _tokens(name) or q in n:
            hits.setdefault(r["person_id"], name)
    return sorted(hits.items())


def cards(query: str) -> list[dict]:
    """`find`, resolved to full cards with the match reason attached, for a tool to show."""
    out = []
    for pid, reason in find(query):
        card = get(pid)
        if card is not None:
            card["reason"] = reason
            out.append(card)
    return out


# Common words carry no signal for a note search; dropping them keeps "who do I know …"
# from matching every note through its function words (the keyword lane has no semantic
# lane yet to rescue precision). A query left with no content word abstains — honest, not
# everyone. Acronym/paraphrase queries ("in IT", "fixes up old boats") lean on the semantic
# lane added in a later increment; this lane answers content-word queries.
_STOPWORD_TEXT = (
    "a an and or but the is are was were be been being am do does did to of in on at "
    "for with my your our their his her its it i you he she we they me us them this "
    "that these those who whom what which whose how when where why can could would "
    "should will shall may might must have has had about as by from into out up over "
    "under again"
)
_STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def content_words(text: str) -> list[str]:
    """The content words of a note query or of a line: lower-cased word tokens, stopwords
    and single characters dropped. Empty when it is all function words (a search then
    abstains)."""
    return [
        t
        for t in re.findall(r"\w+", text.lower())
        if t not in _STOPWORDS and len(t) > 1
    ]


def _keyword_hits(
    query: str, limit: int, person_id: int | None = None
) -> list[tuple[int, int, str]]:
    """The keyword lane: CURRENT notes matching the query's content words, bm25 best-first.
    Content words only, so a function-word-only query matches nothing. `person_id` scopes to
    one person (reaching an old fact on a large profile). Returns (note_id, person_id, text);
    empty when the index is absent (a bare context)."""
    terms = content_words(query)
    if not terms:
        return []
    match = " OR ".join(f'"{t}"' for t in terms)
    scope_sql = " AND n.person_id = ?" if person_id is not None else ""
    params = (match, person_id, limit) if person_id is not None else (match, limit)
    try:
        with store.connect() as conn:
            rows = conn.execute(
                "SELECT n.id, n.person_id, n.text "
                "FROM note_fts JOIN note n ON n.id = note_fts.rowid "
                "WHERE note_fts MATCH ? AND n.superseded_by IS NULL"
                f"{scope_sql} ORDER BY bm25(note_fts), n.id LIMIT ?",
                params,
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [(r["id"], r["person_id"], r["text"]) for r in rows]


def _vector_hits(
    query: str, limit: int, person_id: int | None = None
) -> list[tuple[int, int, str]]:
    """The semantic lane: CURRENT notes whose embedding is within `_NOTE_MAX_DISTANCE` of the
    query, nearest first. The gate is the abstention: an unrelated query leaves it empty
    rather than returning whoever is merely nearest. `person_id` scopes to one person. Skips
    the embedder entirely when no current note is embedded, so an empty or keyword-only store
    never calls it for nothing."""
    scope_sql = " AND person_id = ?" if person_id is not None else ""
    scope_params: tuple = (person_id,) if person_id is not None else ()
    try:
        with store.connect() as conn:
            rows = conn.execute(
                "SELECT id, person_id, text, embedding FROM note "
                f"WHERE embedding IS NOT NULL AND superseded_by IS NULL{scope_sql}",
                scope_params,
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    if not rows:
        return []
    embedded = _embed([query], _EMBED_QUERY)
    if embedded is None:
        return []
    q = np.asarray(embedded[0], dtype=np.float32)
    q_norm = float(np.linalg.norm(q))
    if q_norm == 0.0:
        return []
    scored: list[tuple[float, int, int, str]] = []
    for r in rows:
        v = np.frombuffer(r["embedding"], dtype=np.float32)
        v_norm = float(np.linalg.norm(v))
        if v_norm == 0.0:
            continue
        distance = 1.0 - float(np.dot(q, v)) / (q_norm * v_norm)  # 0 == identical
        if distance <= _NOTE_MAX_DISTANCE:
            scored.append((distance, r["id"], r["person_id"], r["text"]))
    scored.sort(key=lambda s: (s[0], s[1]))
    return [(nid, pid, text) for _d, nid, pid, text in scored[:limit]]


def _rrf_fuse(
    lanes: tuple[list[tuple[int, int, str]], ...], limit: int
) -> list[tuple[int, int, str, float]]:
    """Reciprocal-rank fusion of the ranked lanes (how the files source fuses its two),
    robust to the lanes' incomparable scores: a note in both lanes outranks one in either
    alone. Returns (person_id, note_id, text, score) best-first."""
    score: dict[int, float] = {}
    meta: dict[int, tuple[int, str]] = {}
    for lane in lanes:
        for rank, (nid, pid, text) in enumerate(lane, start=1):
            score[nid] = score.get(nid, 0.0) + 1.0 / (_RRF_K + rank)
            meta.setdefault(nid, (pid, text))
    ranked = sorted(score, key=lambda nid: (-score[nid], nid))[:limit]
    return [(meta[nid][0], nid, meta[nid][1], score[nid]) for nid in ranked]


def search_notes(
    query: str, *, person_id: int | None = None, limit: int = 20
) -> list[tuple[int, int, str, float]]:
    """Hybrid search over CURRENT note text — the description half of find_people. A keyword
    lane (FTS/bm25) and a semantic lane (cosine, distance-gated), fused by reciprocal rank.
    Content words only, so a function-word query abstains; a query that matches no keyword and
    sits far from every note returns nothing — an honest 'nobody'. `person_id` scopes to one
    person, so an OLD fact on a large profile is as reachable by topic as a new one (the card
    shows only the recent window). Returns (person_id, note_id, text, score) best-first; empty
    when the tables/index are absent."""
    keyword = _keyword_hits(query, limit, person_id)
    vector = _vector_hits(query, limit, person_id)
    if not keyword and not vector:
        return []
    return _rrf_fuse((keyword, vector), limit)
