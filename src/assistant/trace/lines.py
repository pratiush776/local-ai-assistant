"""Records taken out of a JSON-lines file (one JSON object per line) after the fact: what
a chat's delete does to the daily turn records (`recorder.erase_chat`) and to the
per-call log (`gateway.erase_calls`)."""

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path


def drop(path: Path, unwanted: Callable[[dict], bool]) -> bool:
    """Rewrite the JSON-lines file `path` without the records `unwanted` picks. A line
    that is not a JSON object is kept as it is. The file is replaced whole (written
    beside it, then renamed over it), so a reader sees it before or after, never half
    written; a file left with no line is removed, and one that loses nothing is not
    touched. True when it lost a record. The caller holds the lock its writer appends
    under."""
    kept: list[str] = []
    lost = False
    with path.open(encoding="utf-8", errors="surrogateescape", newline="") as file:
        for line in file:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                record = None
            if isinstance(record, dict) and unwanted(record):
                lost = True
            else:
                kept.append(line)
    if not lost:
        return False
    if not kept:
        path.unlink()
        return True
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(
            handle, "w", encoding="utf-8", errors="surrogateescape", newline=""
        ) as file:
            file.writelines(kept)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return True
