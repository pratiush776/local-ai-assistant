"""Check a proposed reminder change against explicit words in the user's request.

This is a contradiction check, never permission to act. Keep the usual approval
for matches and for wording we don't recognize. Only consider a direct command,
so a verb in the text of a new reminder cannot turn it into a deletion.
"""

import re
from collections.abc import Sequence
from datetime import date

from assistant.agent import reminder_dates, snapshot
from assistant.conversations.record import Entry
from assistant.tools import store
from assistant.tools.tool import Failure

_READ_ONLY = re.compile(
    r"(?:^|[,.!?] )(?:please )?(?:just check|no reminders?|"
    r"(?:do not|don't) (?:change anything|(?:create|set|add|make) (?:a |any )?reminders?)|"
    r"leave (?:everything|my reminders) (?:unchanged|as (?:it is|they are|is)))"
    r"(?:[,.!?]|$)"
)
_NO_REMINDER = re.compile(r"^(?:please )?(?:do not|don't|never) remind me\b")
_DAY = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_PART = r"(?:morning|afternoon|evening|night|noon|midday)"
_RELATIVE = (
    rf"(?:(?:today|tomorrow|yesterday|tonight)(?:'s)?(?: {_PART})?|"
    rf"(?:this |last |next )?{_PART}(?:'s)?)"
)
_COMMAND = re.compile(
    r"^(?:(?:can|could|would|will) you )?(?:please )?"
    r"(?P<negative>don't |do not |never )?(?:just |only )?"
    r"(?P<verb>delete|remove|cancel|complete|check off|mark) "
    r"(?:just |only )?(?:the |my )?"
    rf"(?:(?P<weekday>{_DAY})(?:'s)? )?"
    rf"(?:(?P<relative>{_RELATIVE}) )?"
    r"(?P<object>(?:[\w-]+ )?reminder|one|it|this|that)\b"
)
_DONE = re.compile(r" (?:as )?(?:done|complete|completed)$")
_ANOTHER_ACTION = re.compile(
    r"(?:[,;.!?] | and | then )(?:please )?(?:delete|remove|cancel|complete|check off|mark|add|move) "
)
_ACTION = "Do you want to delete the reminder or mark it as done?"
_TARGET = "Which reminder do you mean? Please give its title and date."
_NO_CHANGE = "I paused the reminder change. What would you like me to do?"


def _target_conflict(args: dict, weekday: str | None, title: str) -> bool:
    """Compare the stored row, including when a list position overrides the id."""
    from assistant.tools import reminders

    try:
        row = reminders._named(args.get("reminder_id"), args.get("number"))
    except Failure:  # The row disappeared since the tool checked it.
        return True

    def same_day(day: str) -> bool:
        return not weekday or date.fromisoformat(day).strftime("%A").lower() == weekday

    if not same_day(row["date"]):
        return True

    # Both the selected row and its competitors must use the same title
    # normalization. A weekday alone is enough only when it is unique.
    def same_title(text: str) -> bool:
        return not title or _normalized(text) == title

    if not same_title(row["text"]):
        return True
    with store.connect() as conn:
        others = conn.execute(
            "SELECT text, date FROM reminders WHERE id != ?", (row["id"],)
        )
        return any(
            same_title(other["text"]) and same_day(other["date"]) for other in others
        )


def _normalized(message: str) -> str:
    return " ".join(message.casefold().replace("’", "'").split())


def direct_request(message: str) -> bool:
    """A direct command whose proposed changes need checking before narration."""
    text = _normalized(message)
    return bool(
        _COMMAND.match(text)
        or _NO_REMINDER.match(text)
        or reminder_dates.direct_request(text)
        or _READ_ONLY.search(text)
    )


def _listed(own: Sequence[Entry]) -> snapshot.Snapshot | None:
    """A successful list in this turn that still shows reminder rows."""
    if not own:
        return None
    shown = snapshot.latest_in(own, own[-1].turn_id)
    latest = next((e.payload for e in reversed(own) if e.kind == "tool"), None)
    if (
        shown
        and latest
        and latest["tool_name"] == "list_reminders"
        and latest["request_id"] == shown.request_id
        and not latest["is_error"]
        and latest["ms"] is not None
        and any(ref.kind == "reminder" for ref, _ in shown.rows)
    ):
        return shown
    return None


def _relative_target(command: re.Match, tail: str) -> bool:
    # Only match time selectors beside the noun, never words inside a title.
    return bool(
        command["relative"]
        or re.match(rf" (?:(?:on|for|at|in the) )?{_RELATIVE}\b", tail)
    )


def after_list(message: str, own: Sequence[Entry]) -> str | None:
    """A prose reply cannot single out an unverified relative-time target."""
    text = _normalized(message).rstrip(".!?")
    command = _COMMAND.match(text)
    if (
        not command
        or command["negative"]
        or _READ_ONLY.search(text)
        or _ANOTHER_ACTION.search(text)
    ):
        return None
    tail = text[command.end() :]
    if command["verb"] == "mark" and not _DONE.search(tail):
        return None
    if _relative_target(command, tail) and _listed(own):
        return _TARGET
    return None


def deletion_proposal(
    message: str, proposed: dict, own: Sequence[Entry]
) -> dict | None:
    """Recover an explicit deletion from a mistaken completion on a listed row.

    Only suggest the same target. Require a plain, positive command naming
    the full title, a single selector and a verified list from this turn.
    Normal checks, the approval card and its version guard still apply.
    """
    if proposed["name"] != "update_reminder" or not own:
        return None
    args = proposed["arguments"]
    if args.get("done") is not True or set(args) not in (
        {"number", "done"},
        {"reminder_id", "done"},
    ):
        return None
    text = _normalized(message)
    command = _COMMAND.match(text)
    if (
        not command
        or command["negative"]
        or command["verb"] not in ("delete", "remove", "cancel")
        or _relative_target(command, text[command.end() :])
        or command["object"] != "reminder"
        or _READ_ONLY.search(text)
        or _ANOTHER_ACTION.search(text)
    ):
        return None
    title = re.fullmatch(
        r" (?:to|about|for|called|named) ([\w '-]+)[.!?]?", text[command.end() :]
    )
    if not title:
        return None
    shown = _listed(own)
    if not shown:
        return None
    # A number already names a row through the snapshot in _target_conflict.
    # An id must be checked against that same list, too.
    if "reminder_id" in args and not any(
        ref.kind == "reminder" and ref.id == str(args["reminder_id"])
        for ref, _ in shown.rows
    ):
        return None
    target = {key: value for key, value in args.items() if key != "done"}
    with snapshot.settling(shown):
        if _target_conflict(target, command["weekday"], title[1]):
            return None
    return {"name": "delete_reminder", "arguments": target}


def clarification(message: str, name: str, args: dict) -> str | None:
    """A question to ask instead of a conflicting approval, after registry.check.

    Call under the request's snapshot. Read only the person's own message, never
    the model's interpretation or a tool result, for the requested action.
    """
    if name not in ("add_reminder", "delete_reminder", "update_reminder"):
        return None
    text = _normalized(message)
    if _READ_ONLY.search(text) or _NO_REMINDER.match(text):
        return _NO_CHANGE
    if reminder_dates.direct_request(text) and not _ANOTHER_ACTION.search(text):
        if name != "add_reminder":
            return "Did you want a new reminder or a change to an existing one?"
        return None
    command = _COMMAND.match(text)
    if not command:
        return None
    # Multi-step requests cannot all be judged by their first verb. Still
    # respect "don't delete it" in "don't delete it, mark it as done".
    another = _ANOTHER_ACTION.search(text, command.end())
    if another and not command["negative"]:
        return None
    end = another.start() if another else len(text)
    tail = re.split(r"[.!?](?: |$)", text[command.end() : end], maxsplit=1)[0]
    verb = command["verb"]
    if verb == "mark":
        if not _DONE.search(tail):
            return None
        tail = _DONE.sub("", tail)
    if _relative_target(command, tail):
        return _NO_CHANGE if command["negative"] else _TARGET
    # Removing a note, time or word is an edit, even if the sentence starts
    # with "remove the reminder".
    number = re.fullmatch(r" #?(\d+)", tail)
    if (
        tail
        and not number
        and not re.match(r' (?:(?:to|about|for|on|called|named) |["“])', tail)
    ):
        return None
    deleting = verb in ("delete", "remove", "cancel")
    matches = (
        name == "delete_reminder"
        if deleting
        else name == "update_reminder" and args.get("done") is True
    )
    if command["negative"]:
        return _NO_CHANGE if matches or not another else None
    if not matches:
        # An explicit deletion with an ambiguous or mismatched list entry
        # needs a clearer target, not another choice of operation.
        if deleting and name == "update_reminder" and snapshot.seen():
            title = re.fullmatch(r" (?:to|about|for|called|named) (.+)", tail)
            if title and _target_conflict(args, command["weekday"], title[1]):
                return _TARGET
        return _ACTION
    # Completion alone does not authorize a rewrite, even on the right row.
    fields = ("text", "note", "date", "time")
    if not deleting and any(args.get(key) is not None for key in fields):
        from assistant.tools import reminders

        try:
            row = reminders._named(args.get("reminder_id"), args.get("number"))
        except Failure:
            return _TARGET
        if any(args.get(k) is not None and args[k] != row[k] for k in fields):
            return "Should I mark the reminder as done and leave its details unchanged?"
    if number:
        # Printed positions are not database IDs.
        return None if str(args.get("number")) == number[1] else _TARGET
    weekday = command["weekday"]
    if day := re.fullmatch(rf" (?:on|for) ({_DAY})", tail):
        weekday = day[1]
        tail = ""
    title = re.sub(r"^ (?:to|about|for|called|named) ", "", tail).strip(' "“”')
    if (weekday or title) and _target_conflict(args, weekday, title):
        return _TARGET
    return None
