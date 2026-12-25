"""People — the assistant's curated knowledge of who the user knows: `find_people`,
`add_person`, `update_person`, `delete_person`.

A person has a stable id (shown '#id'), the user's names and labels for them, their
confirmed handles (the trust list), and dated notes. `find_people` reads only the
assistant's own data, so it carries no outside text and never taints a turn. The writes
ask for approval (a new contact, a detail change) and carry the trust-change warning after
an outside read; an address added through `update_person` is confirmed by that approval.
`recent_people_notes` lists what the background harvest saved on its own, for the morning
brief; the harvest floor and its consent ledger live in `conversations.people_harvest`.
"""

from datetime import timedelta

from assistant import clock
from assistant.app_view import Ref
from assistant.people import store as people
from assistant.tools.tool import (
    Card,
    Failure,
    Row,
    Tool,
    ToolResult,
    listing,
    not_shown,
)

# How far back the morning brief looks for notes the harvest added on its own. A touch over
# a day so the daily brief overlaps rather than skips; People remains the full record.
LEARNED_WINDOW = timedelta(hours=25)

ADDRESS_NOTE = "Mail from this address will count as {name}'s."
SHOWN = 20  # the longest list of matches given back whole
# People evidence budget: a card shows at most this many of a person's most-recent notes,
# each capped to this many characters, so a profile costs the model the same whether it
# holds 5 notes or 800 (the rest are summarised as "+N earlier"). The builder's result_cap
# is the outer belt; this keeps the card clean and whole-noted well under it.
NOTES_SHOWN = 12
NOTE_CHARS = 240


def _person_id(value) -> int:
    """`value` as a person id, or a `Failure` naming no such person."""
    try:
        pid = int(value)
    except (TypeError, ValueError):
        raise Failure(f"'{value}' is not a person id (the number after '#').") from None
    if not people.exists(pid):
        raise Failure(f"No person with id #{pid}.")
    return pid


# ---------- formatting ----------


def _handle_line(h: dict) -> str:
    mark = "confirmed" if h["confirmed"] else "unconfirmed"
    return f"  {h['kind']}: {h['original']} ({mark})"


def _relation_phrase(self_id: int, r: dict) -> str:
    """One link, phrased from the card it shows on, in the link's stored direction — never
    an invented inverse. The '[#id]' is the link's own id (for remove_relation_id)."""
    if r["from_id"] == self_id:  # this person's <label> is the other person
        return f"[#{r['id']}] {r['label']}: {r['to_name']} (#{r['to_id']})"
    return f"[#{r['id']}] {r['from_name']}'s {r['label']} (#{r['from_id']})"


def _card(card: dict) -> str:
    """One person's whole card as the model reads it."""
    lines = [f"#{card['id']} {card['display_name']}"]
    labels = [n["text"] for n in card["names"] if n["kind"] == "label"]
    if labels:
        lines.append(f"  also: {', '.join(labels)}")
    lines += [_handle_line(h) for h in card["handles"]]
    notes = card["notes"]
    if notes:
        lines.append("  notes:")
        if len(notes) > NOTES_SHOWN:
            # The budget: show the most-recent window and point at the real way to reach an
            # OLDER one — a topic search (find_people by a description, or search_knowledge),
            # which ranks by relevance so an old note is as reachable as a new one. There is
            # no "dump them all" affordance until the People view (Phase 4).
            lines.append(
                f"   (+{len(notes) - NOTES_SHOWN} earlier notes not shown: look for "
                "people by a topic, such as sailing, to see a specific one)"
            )
        lines += [
            f"   - [#{n['id']}] {_snippet(n['text'], NOTE_CHARS)}"
            for n in notes[-NOTES_SHOWN:]
        ]
    if card.get("relations"):
        lines.append("  links:")
        lines += [f"   - {_relation_phrase(card['id'], r)}" for r in card["relations"]]
    if not card["handles"]:
        lines.append("  (no address or number saved)")
    return "\n".join(lines)


def _candidate(card: dict) -> str:
    """One line for a person among several matches: who they are and why they matched."""
    labels = [n["text"] for n in card["names"] if n["kind"] == "label"]
    who = f" — {', '.join(labels)}" if labels else ""
    return f"#{card['id']} {card['display_name']}{who}"


# ---------- find ----------


def _snippet(text: str, width: int = 90) -> str:
    """One note, collapsed to a single line and cut to `width` for a candidate row."""
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _by_notes(query: str) -> str:
    """Nobody matched by name/label/handle — fall back to whose NOTES fit the query (the
    description half: 'who do I know who restores boats?'). One line per person, best note
    first. Kept separate from identity matching so an exact lookup is never diluted by a
    stray note that happens to mention the name."""
    hits = people.search_notes(query)
    if not hits:
        return f"No saved person matches '{query}'."
    seen: dict[int, str] = {}  # person_id -> best matching note, in score order
    for pid, _note_id, text, _score in hits:
        seen.setdefault(pid, text)
    lines = [
        f'#{pid} {people.display_name(pid) or f"#{pid}"} — note: "{_snippet(text)}"'
        for pid, text in seen.items()
    ]
    body = listing(lines, SHOWN, "look one up by name")
    return (
        f"No one matches '{query}' by name, but these people's notes do:\n{body}\n"
        "If it is not clear which one the user means, ask before acting on one."
    )


def _everyone() -> str:
    """Everybody saved, by name, a line each (`_candidate`'s form)."""
    lines = []
    for row in people.list_people(limit=SHOWN):
        who = f" — {', '.join(row['labels'])}" if row["labels"] else ""
        lines.append(f"#{row['id']} {row['display_name']}{who}")
    if not lines:
        return "Nobody is saved in People yet."
    left = people.count_people() - len(lines)
    if left > 0:
        lines.append(not_shown(left, "look one up by name"))
    return "\n".join(lines)


def _find_people(query: str | None = None) -> str:
    """The saved people `query` fits; everybody with none."""
    if query is None or not str(query).strip():
        return _everyone()
    matches = people.cards(query)
    if not matches:
        return _by_notes(query)  # no identity match → the description-search half
    if len(matches) == 1:
        return _card(matches[0])
    lines = [_candidate(c) for c in matches]
    body = listing(lines, SHOWN, "say which one by name")
    return (
        f"{len(matches)} people match '{query}':\n{body}\n"
        "If it is not clear which one the user means, ask before acting on one."
    )


# ---------- add ----------


def _ref(pid: int) -> Ref:
    """A person as Knowledge lists them."""
    return Ref("person", f"person-{pid}")


def _said(text: str, pid: int) -> ToolResult:
    """What a change made says, naming the person it was made to (`changed`)."""
    return ToolResult(text, data={"changed": [_ref(pid)]})


def _check_add(
    name: str,
    label: str = "",
    note: str = "",
    is_business: bool = False,
    address: str = "",
) -> None:
    if not str(name).strip():
        raise Failure("A person needs a name.")


def _vouch(pid: int, address: str) -> None:
    """Save an address for a person: the user asked for it, or said yes to it on a card,
    so it is stored confirmed and joins the trust list the security floors read. In a
    turn that read someone else's text both writes that reach here ask first
    (`trust_changing`, `engine._at_once`)."""
    people.add_handle(pid, address, confirmed=True)


def _add_person(
    name: str,
    label: str = "",
    note: str = "",
    is_business: bool = False,
    address: str = "",
) -> ToolResult:
    _check_add(name, label, note, is_business, address)
    labels = (label,) if str(label).strip() else ()
    pid = people.create_person(name, is_business=bool(is_business), labels=labels)
    if _given(address) is not None:
        _vouch(pid, _given(address))
    if str(note).strip():
        people.add_note(pid, note)
    tail = f" ({label.strip()})" if str(label).strip() else ""
    return _said(f"Added #{pid} {name.strip()}{tail} to People.", pid)


def _card_add(args: dict) -> Card:
    """The question before a person is added: their name and each detail given."""
    _check_add(args.get("name", ""))
    name = str(args["name"]).strip()
    rows = [Row("Name", name)]
    label = str(args.get("label", "")).strip()
    if label:
        rows.append(Row("Label", label))
    address = _given(args.get("address"))
    if address is not None:
        rows.append(Row(_handle_label(address), address))
    note = str(args.get("note", "")).strip()
    if note:
        rows.append(Row("Note", note))
    if args.get("is_business"):
        rows.append(Row("Kind", "A business or shared inbox"))
    return Card(
        kind="person",
        title=f"Add {name} to People?",
        action="Add to People",
        rows=tuple(rows),
        note=ADDRESS_NOTE.format(name=name) if "@" in (address or "") else None,
        done="Added to People",
        not_done="Not added",
        failed="Couldn't add them to People",
    )


# ---------- update ----------


def _planned_update(
    person_id,
    handle: str | None = None,
    label: str | None = None,
    note: str | None = None,
    new_name: str | None = None,
    remove_note_id=None,
    remove_handle_id=None,
    relation: str | None = None,
    related_to=None,
    remove_relation_id=None,
) -> tuple[int, list[str]]:
    """The person and the changes an update asks for, in words — a `Failure` if nothing
    was given or the person is gone (checked before anybody is asked). A relation is
    validated here too: it needs both a label and a related_to id, that person must exist,
    and nobody links to themselves — so the approval card is always a true full sentence."""
    pid = _person_id(person_id)
    changes = []
    if handle is not None and str(handle).strip():
        changes.append(f"add {str(handle).strip()}")
    if label is not None and str(label).strip():
        changes.append(f"add the label '{str(label).strip()}'")
    if note is not None and str(note).strip():
        changes.append("add a note")
    if new_name is not None and str(new_name).strip():
        changes.append(f"rename to '{str(new_name).strip()}'")
    if relation is not None and str(relation).strip():
        if related_to is None:
            raise Failure(
                "To record a relationship, also give related_to — the id of the other "
                "person (find or add them first)."
            )
        to_id = _person_id(related_to)
        if to_id == pid:
            raise Failure("A person can't be linked to themselves.")
        # The stored direction: the related_to person is THIS person's <relation>.
        changes.append(
            f"record that {people.display_name(to_id)} (#{to_id}) is "
            f"{people.display_name(pid)}'s {str(relation).strip()}"
        )
    elif related_to is not None:
        raise Failure(
            "related_to needs a relationship label too (e.g. relation='manager')."
        )
    if remove_note_id is not None:
        changes.append(f"remove note #{remove_note_id}")
    if remove_handle_id is not None:
        changes.append(f"remove handle #{remove_handle_id}")
    if remove_relation_id is not None:
        changes.append(f"remove link #{remove_relation_id}")
    if not changes:
        raise Failure(
            "Nothing to change: say what is new about them, or what to take out."
        )
    return pid, changes


def _check_update(person_id, **kw) -> None:
    _planned_update(person_id, **kw)


def _update_person(
    person_id,
    handle: str | None = None,
    label: str | None = None,
    note: str | None = None,
    new_name: str | None = None,
    remove_note_id=None,
    remove_handle_id=None,
    relation: str | None = None,
    related_to=None,
    remove_relation_id=None,
) -> ToolResult:
    pid, changes = _planned_update(
        person_id,
        handle,
        label,
        note,
        new_name,
        remove_note_id,
        remove_handle_id,
        relation,
        related_to,
        remove_relation_id,
    )
    if handle is not None and str(handle).strip():
        _vouch(pid, str(handle).strip())
    if label is not None and str(label).strip():
        people.add_name(pid, str(label).strip(), kind="label")
    if note is not None and str(note).strip():
        people.add_note(pid, str(note).strip())
    if new_name is not None and str(new_name).strip():
        people.rename(pid, str(new_name).strip())
    if remove_note_id is not None:
        people.remove_note(int(remove_note_id), pid)
    if remove_handle_id is not None:
        people.remove_handle(int(remove_handle_id), pid)
    if relation is not None and str(relation).strip():
        # Stored direction: related_to is THIS person's <relation> (validated above).
        people.add_relation(pid, int(related_to), str(relation).strip())
    if remove_relation_id is not None:
        people.remove_relation(int(remove_relation_id), pid)
    return _said(f"Updated #{pid}: {', '.join(changes)}.", pid)


_HANDLE_LABELS = {"email": "Email", "phone": "Phone"}


def _handle_label(handle: str) -> str:
    """What an address is, in a word: 'Email' for one with an '@', 'Phone' for a
    number, else 'Address'."""
    if "@" in handle:
        return "Email"
    if people.looks_like_handle(handle):
        return "Phone"
    return "Address"


def _given(value) -> str | None:
    """A text argument as the update uses it: its ends cut; None when it is not given
    or empty (the update then leaves that detail alone)."""
    if value is None or not str(value).strip():
        return None
    return str(value).strip()


def _card_update(args: dict) -> Card:
    """The question before a person is changed: who it is, by the new name when that
    changes. Adding an address and nothing else is saving whose mail it is; any other
    change is one row each, in words, a removed note, address or link shown as it is
    now."""
    pid, _ = _planned_update(
        args.get("person_id"),
        args.get("handle"),
        args.get("label"),
        args.get("note"),
        args.get("new_name"),
        args.get("remove_note_id"),
        args.get("remove_handle_id"),
        args.get("relation"),
        args.get("related_to"),
        args.get("remove_relation_id"),
    )
    card = people.get(pid) or {}
    name = card.get("display_name") or ""
    handle = _given(args.get("handle"))
    others = [
        _given(args.get(key)) for key in ("label", "note", "new_name", "relation")
    ] + [
        args.get(key)
        for key in ("remove_note_id", "remove_handle_id", "remove_relation_id")
    ]
    new_name = _given(args.get("new_name"))
    person = Row("Person", new_name or name, name if new_name else None)
    if handle is not None and all(value is None for value in others):
        return Card(
            kind="person",
            title=f"Save this address for {name}?",
            action="Save address",
            rows=(person, Row(_handle_label(handle), handle)),
            note=ADDRESS_NOTE.format(name=name),
            done="Address saved",
            not_done="Not saved",
            failed="Couldn't save the address",
            refs=(_ref(pid),),
        )
    rows = [person]
    if handle is not None:
        rows.append(Row(_handle_label(handle), handle))
    if _given(args.get("label")) is not None:
        rows.append(Row("Label", _given(args.get("label"))))
    if _given(args.get("note")) is not None:
        rows.append(Row("Note", _given(args.get("note"))))
    if _given(args.get("relation")) is not None:
        other = people.display_name(int(args["related_to"]))
        rows.append(Row("Link", f"{other} is {name}'s {_given(args['relation'])}"))
    if args.get("remove_note_id") is not None:
        note = _detail(card.get("notes", []), args["remove_note_id"])
        rows.append(Row("Remove note", note["text"] if note else "Not on their card"))
    if args.get("remove_handle_id") is not None:
        gone = _detail(card.get("handles", []), args["remove_handle_id"])
        rows.append(
            Row(
                f"Remove {_HANDLE_LABELS.get(gone['kind'], 'address').lower()}",
                gone["original"],
            )
            if gone
            else Row("Remove address", "Not on their card")
        )
    if args.get("remove_relation_id") is not None:
        link = _detail(card.get("relations", []), args["remove_relation_id"])
        rows.append(
            Row("Remove link", _link_in_words(link) if link else "Not on their card")
        )
    return Card(
        kind="person",
        title=f"Change {name} in People?",
        action="Save changes",
        rows=tuple(rows),
        note=None,
        done="People updated",
        not_done="Not changed",
        failed="Couldn't change People",
        refs=(_ref(pid),),
    )


def _detail(details: list[dict], detail_id) -> dict | None:
    """The note, address or link of a person's card that `detail_id` names, or None."""
    try:
        wanted = int(detail_id)
    except (TypeError, ValueError):
        return None
    return next((d for d in details if d["id"] == wanted), None)


def _link_in_words(link: dict) -> str:
    """A link as a sentence: 'Sam is Maya's husband'."""
    return f"{link['to_name']} is {link['from_name']}'s {link['label']}"


# ---------- delete ----------


def _check_delete(person_id) -> None:
    _person_id(person_id)


def _delete_person(person_id) -> ToolResult:
    pid = _person_id(person_id)
    card = people.get(pid)
    name = card["display_name"] if card else f"#{pid}"
    people.delete_person(pid)
    return _said(
        f"Removed {name} (#{pid}) from People — their notes, handles and links too.",
        pid,
    )


def _card_delete(args: dict) -> Card:
    """The question before a person is removed: who they are."""
    pid = _person_id(args.get("person_id"))
    name = people.display_name(pid) or ""
    return Card(
        kind="person",
        title=f"Remove {name} from People?",
        action="Remove from People",
        rows=(Row("Person", name),),
        note="Their notes, addresses and links go too.",
        done="Removed from People",
        not_done="Not removed",
        failed="Couldn't remove them from People",
        refs=(_ref(pid),),
    )


# ---------- the menu entries ----------

_PERSON_ID = {
    "type": "integer",
    "description": "The person's id: the number after '#' in find_people.",
}

find_people = Tool(
    name="find_people",
    description="Look up the people the user knows — by name, nickname, your label for "
    "them ('mom', 'my dentist'), their email/phone, OR by what the user knows about them "
    "('who restores boats', 'who works in design'). Returns who matches, with their saved "
    "address, notes and relationships. Use for who someone is, how they are connected to "
    "others, or what the user knows about them.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "A name, nickname, label, email or phone — or a short "
                "description of the person ('who does photography'). Leave out for "
                "everyone.",
            }
        },
        "required": [],
    },
    run=_find_people,
    asks=False,
)


def _recent_people_notes() -> str:
    """The notes the harvest added to People on its own in the last day — for the morning
    brief's 'what I learned'. Reads only the assistant's own data, so it carries no outside
    text and never taints a turn."""
    cutoff = (clock.now() - LEARNED_WINDOW).isoformat()
    rows = people.recent_silent_notes(since=cutoff)
    if not rows:
        return "No notes added on my own in the last day."
    return listing(
        [f"{r['person']}: {r['note']}" for r in rows],
        SHOWN,
        "open the People view for the rest",
    )


recent_people_notes = Tool(
    name="recent_people_notes",
    description="List the notes I saved to People on my own in the last day, from the "
    "nightly harvest of the user's conversations — for the morning brief's 'what I "
    "learned'. No arguments.",
    parameters={"type": "object", "properties": {}},
    run=_recent_people_notes,
    asks=False,
)

add_person = Tool(
    name="add_person",
    description="Save a new person to the user's People. A name alone is enough. Use "
    "on an explicit 'add so-and-so'.",
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Their name."},
            "label": {
                "type": "string",
                "description": "How the user refers to them ('my hiking friend', 'mom').",
            },
            "note": {"type": "string", "description": "A fact to remember about them."},
            "is_business": {
                "type": "boolean",
                "description": "true for a business or shared inbox, not a person.",
            },
            "address": {"type": "string", "description": "Their email or phone."},
        },
        "required": ["name"],
    },
    run=_add_person,
    trust_changing=True,
    undo=True,
    card=_card_add,
    check=_check_add,
)

update_person = Tool(
    name="update_person",
    description="Change a saved person by their id: add an address/phone, a label, a "
    "note, or a relationship to another person ('Maya's husband is Sam'), rename them, or "
    "remove one of their details. Give only what changes.",
    parameters={
        "type": "object",
        "properties": {
            "person_id": _PERSON_ID,
            "handle": {
                "type": "string",
                "description": "An email or phone to add to them.",
            },
            "label": {"type": "string", "description": "A label/nickname to add."},
            "note": {"type": "string", "description": "A note to add."},
            "new_name": {"type": "string", "description": "A new display name."},
            "relation": {
                "type": "string",
                "description": "A relationship to record in the user's words, read as "
                "'<related_to> is <this person>'s <relation>'. E.g. relation='husband' with "
                "related_to Sam's id records that Sam is this person's husband. Needs "
                "related_to.",
            },
            "related_to": {
                "type": "integer",
                "description": "The id (from find_people) of the other person a relation is "
                "to. Find or add that person first.",
            },
            "remove_note_id": {
                "type": "integer",
                "description": "Id of a note to remove (from find_people).",
            },
            "remove_handle_id": {
                "type": "integer",
                "description": "Id of a handle to remove.",
            },
            "remove_relation_id": {
                "type": "integer",
                "description": "Id of a link to remove (the '[#id]' on a link line).",
            },
        },
        "required": ["person_id"],
    },
    run=_update_person,
    trust_changing=True,
    undo=True,
    card=_card_update,
    check=_check_update,
)

delete_person = Tool(
    name="delete_person",
    description="Remove a person from the user's People for good — their notes, handles "
    "and links. Only when the user asks to remove or forget them.",
    parameters={
        "type": "object",
        "properties": {"person_id": _PERSON_ID},
        "required": ["person_id"],
    },
    run=_delete_person,
    destroys=True,
    deletes=True,
    trust_changing=True,
    undo=True,
    card=_card_delete,
    check=_check_delete,
)
