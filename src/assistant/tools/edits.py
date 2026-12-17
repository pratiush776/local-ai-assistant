"""Instruction-based picture edits. Only the chat supplies the pictures.

An edit request carries no file paths or attachment IDs. Both preview and
execution resolve the same user-selected inputs, with a fingerprint over the
ordered files, their bytes, the requested area and the exact instruction.
"""

import re
from collections.abc import Sequence
from pathlib import Path

from assistant.conversations import attachments, record
from assistant.media import jobs
from assistant.tools import approval_guard
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult, turn

NAME = "edit_picture"
ANIMATE = "animate_picture"
SOURCE_TOOLS = frozenset({NAME, ANIMATE})
STARTED = 'Started editing a copy of the picture. Requested change: "{instruction}".'
ANIMATED = 'Started animating the picture. Requested motion: "{instruction}" ({seconds} seconds).'
SELECT = "Attach a picture or choose Edit on the version you want to change."
AMBIGUOUS = "Which picture should I edit? Choose Edit on the one you want to change."
SELECT_FRAME = "Attach one picture or choose Animate on the picture you want to use."
UNAVAILABLE = "Picture editing isn’t available on this Mac."
_MULTIPLE = re.compile(
    r"\b(?:combine|merge|blend|both|together|collage|composite|references?|"
    r"(?:from|using|use|like|of) (?:the )?(?:second|third|fourth|other|another) (?:image|picture|photo|one)|"
    r"(?:from|using|use|like|of) (?:image|picture|photo) [2-4])\b",
    re.IGNORECASE,
)


def previous(
    entries: Sequence[record.Entry], current: record.Entry, db_path: Path
) -> tuple[str, ...]:
    """Only continue the immediately preceding picture turn. A rendering or
    failed job never silently falls back to its inputs or an earlier result."""
    last = next(
        (e for e in reversed(entries) if e.kind == "user" and e.id < current.id),
        None,
    )
    if last is None:
        return ()
    made = [
        job
        for job in jobs.of_thread(current.thread_id, db_path=db_path)
        if job.turn_id == last.turn_id and job.kind == jobs.KIND
    ]
    if made:
        if len(made) != 1:
            raise Failure(AMBIGUOUS)
        [job] = made
        if job.state in jobs.UNFINISHED:
            raise Failure(
                "That picture is still in progress. Please wait for it to finish."
            )
        if job.state != "done" or not job.attachment_id:
            raise Failure(SELECT)
        return (job.attachment_id,)
    return tuple(
        picture["id"]
        for entry in entries
        if entry.turn_id == last.turn_id and entry.kind in {"assistant", "user"}
        for picture in attachments.pictures(entry.payload.get("attachments", []))
    )


def _inputs(worker: jobs.Worker, instruction: str, animation: bool):
    place = turn()
    if place is None:
        raise Failure("A picture can only be edited in a chat.")
    thread_id, turn_id = place
    entries = record.entries(thread_id, db_path=worker.db_path)
    message = next(
        (e for e in entries if e.kind == "user" and e.turn_id == turn_id), None
    )
    if message is None:
        raise Failure(SELECT)
    user = message.payload
    ids = tuple(a["id"] for a in attachments.pictures(user.get("attachments", [])))
    if not ids:
        ids = previous(entries, message, worker.db_path)
        if not ids:
            raise Failure(SELECT_FRAME if animation else SELECT)
        if len(ids) > 1:
            raise Failure(SELECT_FRAME if animation else AMBIGUOUS)
    if animation:
        if len(ids) != 1 or user.get("edit"):
            raise Failure(SELECT_FRAME)
        return thread_id, turn_id, ids, None
    if len(ids) > 1 and not (user.get("edit") or _MULTIPLE.search(user["text"])):
        raise Failure(AMBIGUOUS)
    region = tuple(user["region"]) if user.get("region") else None
    if reason := jobs.edit_ready(worker.engine, instruction, ids, region):
        raise Failure(reason)
    return thread_id, turn_id, ids, region


def validate(worker: jobs.Worker, instruction: str, *, animation: bool = False) -> None:
    if not isinstance(instruction, str) or not instruction.strip():
        raise Failure("What would you like to change in the picture?")
    if len(instruction) > 4000 or "\x00" in instruction:
        raise Failure("Please describe the change in up to 4,000 characters.")
    if turn() is not None:
        _inputs(worker, instruction.strip(), animation)


def bound(worker: jobs.Worker, instruction: str, *, seconds: int | None = None):
    """The approved change includes the actual offered length for an animation."""
    animation = seconds is not None
    thread_id, turn_id, ids, region = _inputs(worker, instruction, animation)
    try:
        hashes = jobs.source_hashes(thread_id, ids, db_path=worker.db_path)
    except ValueError as exc:
        raise Failure(str(exc)) from exc
    approval_guard.bind(
        ANIMATE if animation else NAME,
        None,
        thread_id,
        turn_id,
        instruction,
        ids,
        hashes,
        region,
        seconds,
    )
    return thread_id, turn_id, ids, region, hashes


def tool(worker: jobs.Worker, source: str) -> Tool:
    def check(instruction: str) -> None:
        validate(worker, instruction)

    def card(args: dict) -> Card:
        instruction = args["instruction"].strip()
        _, _, ids, region, _ = bound(worker, instruction)
        rows = [Row("Change", instruction)]
        if len(ids) > 1:
            rows.append(Row("Source", "First picture, using the others as references"))
        if region is not None:
            rows.append(Row("Area", "Selected area only"))
        return Card(
            kind="picture",
            title="Edit this picture?",
            action="Edit picture",
            rows=tuple(rows),
            note="I’ll save a new copy and keep the original.",
            done="Edit started",
            not_done="No edit",
            failed="Couldn’t start the edit",
            source_ids=ids,
            region=region,
        )

    def run(instruction: str) -> ToolResult:
        instruction = instruction.strip()
        thread_id, turn_id, ids, region, hashes = bound(worker, instruction)
        try:
            job, _ = worker.add_edit(
                thread_id, turn_id, instruction, ids, region=region, hashes=hashes
            )
        except ValueError as exc:
            raise Failure(str(exc)) from exc
        return ToolResult(
            STARTED.format(instruction=job.description),
            {"reply": "", "job": jobs.page(job, db_path=worker.db_path)},
        )

    return Tool(
        name=NAME,
        source=source,
        description=(
            "Change a picture the user attached or just made in this chat. "
            "Use only when the user asks for an edit. Give the short change "
            "and what to preserve. For new pictures use make_picture."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instruction": {"type": "string", "description": "What to change."}
            },
            "required": ["instruction"],
        },
        check=check,
        run=run,
        card=card,
        asks=True,
    )
