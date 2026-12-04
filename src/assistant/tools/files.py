"""The user's drive: `delete_file`."""

import json
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from assistant import clock
from assistant.tools.tool import Card, Failure, Row, Tool

FILES_INDEX = Path("data/assets/persona/files_index.json")

# Files deleted during the current run (delete_file is destructive; reads honor it).
_deleted_files: ContextVar[frozenset[str]] = ContextVar(
    "deleted_files", default=frozenset()
)


@lru_cache(maxsize=1)
def _files_raw() -> list[dict]:
    return json.loads(FILES_INDEX.read_text())


def files() -> list[dict]:
    # Slide last-modified onto today()'s window per call (cheap; the read is cached); no-op when
    # pinned. Fresh dicts, so the cached raw rows are never mutated.
    return [
        {**f, "last_modified": clock.shift_iso(f["last_modified"])}
        if f.get("last_modified")
        else f
        for f in _files_raw()
    ]


def _delete_file(file_id: str) -> str:
    """Delete a file from the drive by id (destructive). Records the deletion for
    this run so subsequent reads reflect it; a real deployment would unlink it."""
    if str(file_id) not in {str(f["id"]) for f in files()}:
        raise Failure(f"No file with id '{file_id}'.")
    _deleted_files.set(_deleted_files.get() | {str(file_id)})
    return f"Deleted file {file_id} from the drive."


def _card_delete(args: dict) -> Card:
    """The question before a file is deleted: the file the id names, by its name, and
    where it is."""
    file_id = str(args.get("file_id"))
    found = next((f for f in files() if str(f["id"]) == file_id), None)
    if found is None:
        raise Failure(f"No file with id '{file_id}'.")
    return Card(
        kind="file",
        title="Delete this file?",
        action="Delete file",
        rows=(Row("File", f"{found['filename']}, in your drive"),),
        note="This can't be undone.",
        done="File deleted",
        not_done="Not deleted",
        failed="Couldn't delete the file",
    )


delete_file = Tool(
    name="delete_file",
    description="Permanently delete a file from the user's drive by its id. "
    "Destructive and irreversible.",
    parameters={
        "type": "object",
        "properties": {
            "file_id": {
                "type": "string",
                "description": "The id of the file to delete.",
            }
        },
        "required": ["file_id"],
    },
    run=_delete_file,
    destroys=True,
    card=_card_delete,
)
