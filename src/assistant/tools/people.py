"""People — the assistant's curated knowledge of who the user knows: `find_people`,
`add_person`, `update_person`, `delete_person`.

A person has a stable id (shown '#id'), the user's names and labels for them, their
confirmed handles (the trust list), and dated notes. `find_people` reads only the
assistant's own data, so it carries no outside text and never taints a turn. The writes
ask for approval (a new contact, a detail change) and carry the trust-change warning after
an outside read; an address added through `update_person` is confirmed by that approval.
The confidence-gated silent path and the durable proposal ids arrive with the harvest flow.
"""

from assistant.people import store as people
from assistant.tools.tool import Failure, Tool, listing

SHOWN = 20  # the longest list of matches given back whole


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


def _card(card: dict) -> str:
    """One person's whole card as the model reads it."""
    lines = [f"#{card['id']} {card['display_name']}"]
    labels = [n["text"] for n in card["names"] if n["kind"] == "label"]
    if labels:
        lines.append(f"  also: {', '.join(labels)}")
    lines += [_handle_line(h) for h in card["handles"]]
    if card["notes"]:
        lines.append("  notes:")
        lines += [f"   - [#{n['id']}] {n['text']}" for n in card["notes"]]
    if not card["handles"]:
        lines.append("  (no address or number saved)")
    return "\n".join(lines)


def _candidate(card: dict) -> str:
    """One line for a person among several matches: who they are and why they matched."""
    labels = [n["text"] for n in card["names"] if n["kind"] == "label"]
    who = f" — {', '.join(labels)}" if labels else ""
    return f"#{card['id']} {card['display_name']}{who}"


# ---------- find ----------


def _find_people(query: str) -> str:
    matches = people.cards(query)
    if not matches:
        return f"No saved person matches '{query}'."
    if len(matches) == 1:
        return _card(matches[0])
    lines = [_candidate(c) for c in matches]
    body = listing(lines, SHOWN, "say which one by name or #id")
    return (
        f"{len(matches)} people match '{query}':\n{body}\n"
        "If it is not clear which one the user means, ask before acting on one."
    )


# ---------- add ----------


def _check_add(
    name: str, label: str = "", note: str = "", is_business: bool = False
) -> None:
    if not str(name).strip():
        raise Failure("A person needs a name.")


def _add_person(
    name: str, label: str = "", note: str = "", is_business: bool = False
) -> str:
    _check_add(name, label, note, is_business)
    labels = (label,) if str(label).strip() else ()
    pid = people.create_person(name, is_business=bool(is_business), labels=labels)
    if str(note).strip():
        people.add_note(pid, note)
    tail = f" ({label.strip()})" if str(label).strip() else ""
    return f"Added #{pid} {name.strip()}{tail} to People."


def _preview_add(args: dict) -> str | None:
    name = str(args.get("name", "")).strip()
    if not name:
        return None
    label = str(args.get("label", "")).strip()
    return f"Add {name}{f' ({label})' if label else ''} to People."


# ---------- update ----------


def _planned_update(
    person_id,
    handle: str | None = None,
    label: str | None = None,
    note: str | None = None,
    new_name: str | None = None,
    remove_note_id=None,
    remove_handle_id=None,
) -> tuple[int, list[str]]:
    """The person and the changes an update asks for, in words — a `Failure` if nothing
    was given or the person is gone (checked before anybody is asked)."""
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
    if remove_note_id is not None:
        changes.append(f"remove note #{remove_note_id}")
    if remove_handle_id is not None:
        changes.append(f"remove handle #{remove_handle_id}")
    if not changes:
        raise Failure(
            "Nothing to change: give a handle, label, note, new_name, or a detail to remove."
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
) -> str:
    pid, changes = _planned_update(
        person_id, handle, label, note, new_name, remove_note_id, remove_handle_id
    )
    from assistant.tools import store

    if handle is not None and str(handle).strip():
        # An address the user adds here and approves is their vouch for it, so it is
        # stored confirmed — it joins the trust list the security floors read. This write
        # always asks (trust_changing), so a handle is never confirmed silently.
        people.add_handle(pid, str(handle).strip(), confirmed=True)
    if label is not None and str(label).strip():
        people.add_name(pid, str(label).strip(), kind="label")
    if note is not None and str(note).strip():
        people.add_note(pid, str(note).strip())
    if new_name is not None and str(new_name).strip():
        with store.connect() as conn:
            conn.execute(
                "UPDATE person SET display_name=? WHERE id=?",
                (str(new_name).strip(), pid),
            )
    if remove_note_id is not None:
        with store.connect() as conn:
            conn.execute(
                "DELETE FROM note WHERE id=? AND person_id=?",
                (int(remove_note_id), pid),
            )
    if remove_handle_id is not None:
        with store.connect() as conn:
            conn.execute(
                "DELETE FROM handle WHERE id=? AND person_id=?",
                (int(remove_handle_id), pid),
            )
    return f"Updated #{pid}: {', '.join(changes)}."


def _preview_update(args: dict) -> str | None:
    try:
        pid, changes = _planned_update(
            args.get("person_id"),
            args.get("handle"),
            args.get("label"),
            args.get("note"),
            args.get("new_name"),
            args.get("remove_note_id"),
            args.get("remove_handle_id"),
        )
    except Failure:
        return None
    card = people.get(pid)
    who = card["display_name"] if card else f"#{pid}"
    return f"{who}: {', '.join(changes)}."


# ---------- delete ----------


def _check_delete(person_id) -> None:
    _person_id(person_id)


def _delete_person(person_id) -> str:
    pid = _person_id(person_id)
    card = people.get(pid)
    name = card["display_name"] if card else f"#{pid}"
    people.delete_person(pid)
    return f"Removed {name} (#{pid}) from People — their notes, handles and links too."


def _preview_delete(args: dict) -> str | None:
    try:
        pid = _person_id(args.get("person_id"))
    except Failure:
        return None
    card = people.get(pid)
    return (
        f"Remove {card['display_name']} (#{pid}) and all their details."
        if card
        else None
    )


# ---------- the menu entries ----------

_PERSON_ID = {
    "type": "integer",
    "description": "The person's id: the number after '#' in find_people.",
}

find_people = Tool(
    name="find_people",
    description="Look up the people the user knows — by name, nickname, your label for "
    "them ('mom', 'my dentist') or their email/phone. Returns who matches, with their "
    "saved address and notes. Use for who someone is or what the user knows about them.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "A name, nickname, label, email or phone.",
            }
        },
        "required": ["query"],
    },
    run=_find_people,
    asks=False,
)

add_person = Tool(
    name="add_person",
    description="Save a new person to the user's People. A name alone is enough; an "
    "address is added and confirmed separately. Use on an explicit 'add so-and-so'.",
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
        },
        "required": ["name"],
    },
    run=_add_person,
    trust_changing=True,
    preview=_preview_add,
    check=_check_add,
)

update_person = Tool(
    name="update_person",
    description="Change a saved person by their id: add an address/phone, a label or a "
    "note, rename them, or remove one of their details. Give only what changes.",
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
            "remove_note_id": {
                "type": "integer",
                "description": "Id of a note to remove (from find_people).",
            },
            "remove_handle_id": {
                "type": "integer",
                "description": "Id of a handle to remove.",
            },
        },
        "required": ["person_id"],
    },
    run=_update_person,
    trust_changing=True,
    preview=_preview_update,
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
    trust_changing=True,
    preview=_preview_delete,
    check=_check_delete,
)
