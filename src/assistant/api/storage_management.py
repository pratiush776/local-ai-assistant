"""Storage settings, chat media versions, and expiration of inactive chats.

A kept file is another directory entry for the same immutable media file. No
prompt, name, or chat identifier is copied. Unlinking either entry leaves the
other one intact. The summary counts a linked file only once.
"""

import os
import shutil
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, FastAPI, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StrictBool

from assistant.agent import engine
from assistant.api.runs import Runs
from assistant.conversations import attachments, harvest, store
from assistant.jobs import control
from assistant.machine import Machine
from assistant.media import editing, jobs
from assistant.media.keeper import Keeper
from assistant.models import gateway
from assistant.volatile import PrivatePath

KEPT = "kept-media"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def expire(db_path: Path, live: Runs, keeper: Keeper) -> list[str]:
    """The web scheduler's 30-day pass. A busy chat waits for a later pass."""
    if isinstance(db_path, PrivatePath) or not control.jobs_enabled() or keeper.away():
        return []

    def remove(thread_id: str, cutoff: str) -> bool:
        if live.hold(thread_id, "deleting") != "held":
            return False
        gone = False
        try:
            if (
                live.naming(thread_id)
                or jobs.unfinished(thread_id, db_path=db_path)
                or not live.settle(thread_id)
                or not engine.settle_background(thread_id)
            ):
                return False
            # The transaction checks pin, last activity and extraction again.
            gone = store.delete_thread_content(
                thread_id, cutoff=cutoff, db_path=db_path
            )
            return gone
        finally:
            live.release(thread_id, gone=gone)

    store.retry_chat_cleanup(db_path=db_path)
    return harvest.delete_expired(datetime.now(UTC), db_path=db_path, remove=remove)


def hide_removed(turns: list[dict], thread_id: str, db_path: Path) -> None:
    """An upload can appear in multiple immutable entries, and a completed
    output can have become the input of a later turn. Do not draw dead links.
    """
    folder = attachments.folder_for_review(thread_id, db_path=db_path)
    known: dict[str, bool] = {}

    def available(key: str) -> bool:
        if key not in known:
            known[key] = (
                folder is not None
                and attachments.is_id(key)
                and not (folder / key).is_symlink()
                and (folder / key).is_file()
            )
        return known[key]

    for turn in turns:
        for key in ("user_attachments", "reply_attachments"):
            turn[key] = [item for item in turn[key] if available(item["id"])]
        turn["jobs"] = [
            job
            for job in turn["jobs"]
            if job["state"] != "done"
            or (job["attachment"] and available(job["attachment"]["id"]))
        ]
        for part in turn["parts"]:
            if part["type"] != "decision":
                continue
            card = part["decision"]
            if any(not available(key) for key in card.get("source_ids", [])):
                # The first picture is the target. Never show a secondary
                # reference as the target if that version was removed.
                card.pop("source_ids", None)
                card.pop("region", None)


def _pressure(root: Path) -> dict:
    free = shutil.disk_usage(root).free
    return {"free_bytes": free, "low_space": free < jobs.DISK_FLOOR_BYTES}


def _amount(paths: Iterable[Path]) -> int:
    """Logical size. Skip symlinks and duplicate inodes in shared model packs."""
    seen: set[tuple[int, int]] = set()
    total = 0
    for root in paths:
        if root.is_symlink():
            continue
        for path in root.rglob("*") if root.is_dir() else [root]:
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                info = path.stat()
            except OSError:  # e.g. scratch files removed during the scan
                continue
            key = (info.st_dev, info.st_ino)
            if key not in seen:
                seen.add(key)
                total += info.st_size
    return total


def _model_paths(machine: Machine) -> Iterator[Path]:
    """The files of the built-in models, and of the engines installed on this Mac."""
    yield from gateway.model_files()
    if machine.video:
        yield machine.video.model
    if machine.pictures:
        yield machine.pictures.model
        if edit := editing.settings(machine.pictures):
            yield edit.model
            if edit.turbo_lora:
                yield edit.turbo_lora
    if machine.voice:
        for value in (machine.voice.speaking_model, machine.voice.listening_model):
            path = Path(value).expanduser()
            if path.is_absolute():
                yield path
            else:
                cache = Path(
                    os.environ.get("HF_HOME", "~/.cache/huggingface")
                ).expanduser()
                yield Path(os.environ.get("HF_HUB_CACHE", cache / "hub")) / (
                    "models--" + value.replace("/", "--")
                )


def _metadata(path: Path) -> dict | None:
    """Validate the media type with only the header, even for large videos."""
    if (
        not attachments.is_id(path.name)
        or path.parent.is_symlink()
        or path.is_symlink()
    ):
        return None
    try:
        if not path.is_file():
            return None
        with path.open("rb") as stream:
            media_type = attachments.media_type(stream.read(12))
            info = os.fstat(stream.fileno())
    except OSError:
        return None
    if media_type is None:
        return None
    return {
        "id": path.name,
        "kind": attachments.KEPT[media_type],
        "media_type": media_type,
        "bytes": info.st_size,
        "created_at": datetime.fromtimestamp(info.st_mtime, UTC).isoformat(),
    }


def _contents(folder: Path | None) -> list[dict]:
    if folder is None or folder.is_symlink():
        return []
    return sorted(
        [info for path in folder.glob("*") if (info := _metadata(path))],
        key=lambda info: info["created_at"],
    )


def _chat(thread_id: str, db_path: Path) -> store.Thread | None:
    thread = store.get_thread(thread_id, db_path=db_path)
    if thread is None or thread.status == "deleted" or thread.job_id is not None:
        return None
    return thread


def _inventory(
    thread: store.Thread, db_path: Path, outputs: dict[tuple[str, str], jobs.Output]
) -> dict:
    files = _contents(attachments.folder_for_review(thread.thread_id, db_path=db_path))
    kept = db_path.parent / KEPT
    roots: dict[str, str] = {}
    uploads = [f["id"] for f in files if (thread.thread_id, f["id"]) not in outputs]
    originals = {
        key: ("Original" if i == 1 else f"Original {i}")
        for i, key in enumerate(uploads, 1)
    }
    for file in files:
        output = outputs.get((thread.thread_id, file["id"]))
        inputs = output.sources if output else None
        if output:
            file["version"] = output.version
            if output.duration_s:
                file["duration_s"] = output.duration_s
            if output.label:
                file["label"] = output.label
        else:
            file["version"] = originals[file["id"]]
        if inputs:
            parent = outputs.get((thread.thread_id, inputs[0]))
            file["source_label"] = (
                parent.version if parent else originals.get(inputs[0], "Original")
            )
        if file["kind"] == "video":
            origin = "video"
        elif inputs is None:
            origin = "upload"
        else:
            origin = "edit" if inputs else "generation"
        pinned = kept / file["id"]
        # Only the first source is the parent, others are reference material.
        # A parent may no longer have a file. Its ancestry stays in the job row.
        root = file["id"]
        visited = set()
        while (
            root not in roots
            and root not in visited
            and (ancestor := outputs.get((thread.thread_id, root)))
            and ancestor.sources
        ):
            visited.add(root)
            root = ancestor.sources[0]
        root = roots.get(root, root)
        for key in visited:
            roots[key] = root
        file.update(
            source_ids=inputs or [],
            root_id=root,
            origin=origin,
            kept=not kept.is_symlink() and not pinned.is_symlink() and pinned.is_file(),
        )
    expires = datetime.fromisoformat(thread.last_message_at) + harvest.LONG_TTL
    return {
        "thread_id": thread.thread_id,
        "title": thread.title,
        "pinned": thread.pinned,
        "expires_at": None if thread.pinned else expires.isoformat(),
        "extracted": thread.extracted_at is not None,
        "bytes": sum(file["bytes"] for file in files),
        "files": files,
    }


def overview(db_path: Path, machine: Machine) -> dict:
    root = db_path.parent
    # Include an upload even when the user never sent its message.
    threads = store.list_threads(limit=None, db_path=db_path)
    sources = jobs.outputs(db_path=db_path)
    items = [
        _inventory(thread, db_path, sources)
        for thread in threads
        if thread.title
        or thread.pinned
        or (root / attachments.FOLDER / thread.thread_id).is_dir()
    ]
    items.sort(key=lambda item: -item["bytes"])
    linked = {f["id"] for item in items for f in item["files"] if f["kept"]}
    kept = [
        {**file, "source_ids": [], "origin": "kept", "kept": True}
        for file in _contents(root / KEPT)
    ]
    # Only named profile paths. Never descend into unrelated folders sharing
    # the database's parent, in particular an active private session.
    totals = {
        "media_bytes": sum(item["bytes"] for item in items),
        "kept_bytes": sum(file["bytes"] for file in kept if file["id"] not in linked),
        "knowledge_bytes": _amount([root / "blobs", *root.glob("rag.db*")]),
        "temporary_bytes": _amount([root / jobs.SCRATCH]),
        "other_bytes": _amount(
            [
                db_path,
                *root.glob(db_path.name + "-*"),
                root / "traces",
                root / "logs",
                root / "settings.json",
                root / "voice-timings.jsonl",
            ]
        ),
        "models_bytes": _amount(_model_paths(machine)),
    }
    return {
        "total_bytes": sum(totals.values()),
        **totals,
        **_pressure(root),
        "threads": items,
        "kept": kept,
    }


class Pin(BaseModel):
    pinned: StrictBool


def _error(status: int) -> JSONResponse:
    reason = {404: "not_found", 409: "busy", 500: "storage"}[status]
    return JSONResponse({"error": reason}, status_code=status)


def install(app: FastAPI, db_path: Path, machine: Machine, live: Runs) -> None:
    if isinstance(db_path, PrivatePath):
        return
    router = APIRouter(prefix="/v0/storage")
    kept = db_path.parent / KEPT

    @router.get("")
    def storage() -> Response:
        return JSONResponse(overview(db_path, machine), headers=NO_STORE)

    @router.get("/pressure")
    def pressure() -> Response:
        return JSONResponse(_pressure(db_path.parent), headers=NO_STORE)

    @router.get("/threads/{thread_id}")
    def versions(thread_id: str) -> Response:
        thread = _chat(thread_id, db_path)
        if thread is None:
            return _error(404)
        sources = jobs.outputs(thread_id=thread_id, db_path=db_path)
        return JSONResponse(_inventory(thread, db_path, sources), headers=NO_STORE)

    @router.put("/threads/{thread_id}/pin")
    def pin(thread_id: str, choice: Pin) -> Response:
        if _chat(thread_id, db_path) is None:
            return _error(404)
        if not store.set_pinned(thread_id, choice.pinned, db_path=db_path):
            return _error(404)
        return Response(status_code=204)

    @router.get("/kept/{key}")
    def show_kept(key: str) -> Response:
        if not attachments.is_id(key):
            return _error(404)
        info = _metadata(kept / key)
        if not info:
            return _error(404)
        return FileResponse(kept / key, media_type=info["media_type"], headers=NO_STORE)

    @router.delete("/kept/{key}")
    def unkeep(key: str) -> Response:
        if not attachments.is_id(key) or kept.is_symlink():
            return _error(404)
        try:
            (kept / key).unlink()
        except FileNotFoundError:
            return _error(404)
        except OSError:
            return _error(500)
        return Response(status_code=204)

    def change(thread_id: str, key: str, *, keep: bool) -> Response:
        if not attachments.is_id(key):
            return _error(404)
        if live.hold(thread_id, "saving") != "held":
            return _error(409)
        try:
            folder = attachments.folder_for_review(thread_id, db_path=db_path)
            if (
                not folder
                or not _chat(thread_id, db_path)
                or not _metadata(folder / key)
            ):
                return _error(404)
            if keep:
                if kept.is_symlink():
                    return _error(500)
                kept.mkdir(exist_ok=True, mode=0o700)
                try:
                    os.link(folder / key, kept / key)
                except FileExistsError:
                    if (kept / key).is_symlink() or not (kept / key).samefile(
                        folder / key
                    ):
                        return _error(500)
            else:
                question = engine.pending_approval(thread_id, db_path=db_path)
                if question and key in question["decision"].get("source_ids", []):
                    return _error(409)
                if not jobs.remove_file(thread_id, key, db_path=db_path):
                    return _error(409)
            return Response(status_code=204)
        except OSError:
            return _error(500)
        finally:
            live.release(thread_id, gone=False)

    @router.put("/threads/{thread_id}/files/{key}/keep")
    def keep(thread_id: str, key: str) -> Response:
        return change(thread_id, key, keep=True)

    @router.delete("/threads/{thread_id}/files/{key}")
    def remove(thread_id: str, key: str) -> Response:
        return change(thread_id, key, keep=False)

    app.include_router(router)
