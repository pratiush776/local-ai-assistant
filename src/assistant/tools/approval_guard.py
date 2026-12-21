"""Bind a pending change to the item and values its approval card was built from.

The record keeps only a fingerprint, separate from the public decision and tool
arguments. A tool calls bind on the very row it previews and again on the values
it will write. The write itself also compares the row revision in SQL.
"""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from assistant.tools.tool import Failure, ToolResult

_preview: ContextVar[dict[str, str] | None] = ContextVar("preview", default=None)
_expected: ContextVar[str | None] = ContextVar("expected", default=None)

_DRAFT = "I couldn't verify the draft change. Check Drafts in Mail before asking again."
_REMINDER = (
    "I couldn't verify the reminder on this card. "
    "Which title and date do you see in Reminders now?"
)
_PROTECTED = {
    "make_and_animate_picture": "I couldn’t verify both steps. Please ask for the picture and video again.",
    "animate_picture": "I couldn’t verify the first frame. Please select the picture again.",
    "edit_picture": "I couldn’t verify this edit. Please select the picture again.",
    "erase_memory": "I couldn’t verify the selected memory. Please open it again in Knowledge.",
    "draft_email": _DRAFT,
    "update_draft": _DRAFT,
    "delete_draft": _DRAFT,
    "update_reminder": _REMINDER,
    "delete_reminder": _REMINDER,
}


@contextmanager
def preview() -> Iterator[dict[str, str]]:
    """Private fields to persist with the question. No second read of its target."""
    fields: dict[str, str] = {}
    token = _preview.set(fields)
    try:
        yield fields
    finally:
        _preview.reset(token)


def fingerprint(name: str, row: sqlite3.Row | None, *values: object) -> str:
    """Identity of the resolved item and values that will be shown or saved."""
    target = (row["id"], row["approval_version"]) if row is not None else None
    payload = json.dumps((name, target, values), sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def approved() -> bool:
    """A recorded approval is currently being checked by run()."""
    return _expected.get() is not None


def bind(name: str, row: sqlite3.Row | None, *values: object) -> None:
    """Record or verify the exact change, including resolved links and list items."""
    fields, expected = _preview.get(), _expected.get()
    if fields is None and expected is None:
        return  # direct calls outside an approval
    version = fingerprint(name, row, *values)
    if fields is not None:
        # An old replaced question might also be rendered to find its earlier values.
        fields.setdefault("target_version", version)
    if expected is not None and expected != version:
        raise Failure(_PROTECTED[name])


def run(name: str, args: dict, version: str | None) -> ToolResult:
    """Apply an approved request. A stale card ends the turn without another try."""
    from assistant.tools import registry

    if name not in _PROTECTED:
        return registry.run(name, args)
    # Older pending decisions and fallback cards have no evidence of what was seen.
    if version:
        token = _expected.set(version)
        try:
            result = registry.run(name, args)
        finally:
            _expected.reset(token)
        if not result.failed:
            return result
    # A missing or reserved row can already have failed registry.check, before
    # bind. Do not let a model reissue a failed change with a different target.
    return ToolResult(_PROTECTED[name], failed=True, data={"stale_approval": True})
