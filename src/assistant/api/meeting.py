"""Personal introductions. Only new, successfully answered turns enter review."""

import logging
import threading
from collections import Counter, deque
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from assistant import clock
from assistant.agent import introductions
from assistant.conversations import store

log = logging.getLogger(__name__)


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["save", "edit", "forget", "undo", "dismiss", "link"]
    revision: int
    text: str | None = Field(default=None, max_length=600)
    space_id: str | None = Field(default=None, max_length=160)


class Meeting:
    """Process in conversation order without delaying chat or replaying history.

    Nothing is enqueued by opening an existing chat or reconnecting a stream.
    Keep the in-memory draft lifetime bounded by this app process.
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.todo = deque()
        self.pending = Counter()
        self.closed = False
        self.worker = None

    def answered(
        self, thread_id: str, wait_for_audio: Callable[[], None] | None = None
    ):
        # Called once before publishing done. A second turn cannot start yet.
        with store.connect(self.path) as db:
            entry = db.execute(
                """SELECT id,turn_id,json_extract(payload,'$.text') AS body
                FROM thread_entries WHERE thread_id=? AND kind='user' ORDER BY id DESC LIMIT 1""",
                (thread_id,),
            ).fetchone()
        if entry is None or not entry["body"] or not entry["turn_id"]:
            return
        from assistant import owner
        from assistant.today import together

        # Privacy choices must survive a quit or a stalled speech reader.
        # The opt-out path performs no inference and validates the saved source.
        if owner.declines(entry["body"]):
            owner.collect(self.path, thread_id, entry["turn_id"], entry["body"])
            together.discard_drafts(self.path, thread_id)
            return
        with self.lock:
            if self.closed:
                return
            self.todo.append(
                (
                    thread_id,
                    entry,
                    clock.local_now().replace(tzinfo=None),
                    wait_for_audio,
                )
            )
            self.pending[thread_id] += 1
            if self.worker is None:
                self.worker = threading.Thread(
                    target=self._work, daemon=True, name="intro-notes"
                )
                self.worker.start()

    def _work(self):
        from assistant import owner
        from assistant.today import together

        while True:
            with self.lock:
                if not self.todo or self.closed:
                    self.worker = None
                    break
                thread_id, entry, at, wait_for_audio = self.todo.popleft()
            try:
                thread = store.get_thread(thread_id, db_path=self.path)
                if not thread or not thread.meeting:
                    continue
                previous_user, prior = introductions.previous_exchange(
                    self.path, thread_id, entry["id"]
                )
                args = (self.path, thread_id, entry["turn_id"], entry["body"])
                try:
                    if not owner.declined(self.path, thread_id):
                        together.collect(*args, prior, at, previous_user=previous_user)
                except Exception:  # noqa: BLE001 - keep private details out of background logs
                    log.warning("Could not prepare an introductory follow-up")
                if wait_for_audio:
                    wait_for_audio()
                if not self.closed:
                    owner.collect(*args)
            except Exception:  # noqa: BLE001 - keep private details out of background logs
                log.warning("Could not prepare introductory notes")
            finally:
                try:
                    if not store.get_thread(thread_id, db_path=self.path):
                        owner.dropped(self.path, thread_id)
                        together.dropped(self.path, thread_id)
                except Exception:  # noqa: BLE001 - maintenance retries interrupted deletion
                    log.warning("Could not clear introductory notes after deletion")
                finally:
                    with self.lock:
                        self.pending[thread_id] -= 1
                        if not self.pending[thread_id]:
                            del self.pending[thread_id]
        if self.closed:
            self._clear()

    def _clear(self):
        from assistant import owner
        from assistant.today import together

        owner.close(self.path)
        together.close(self.path)

    def close(self):
        with self.lock:
            self.closed = True
            self.todo.clear()
        self._clear()


def _result(payload):
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def install(app: FastAPI, prefix: str, service: Meeting):
    path = service.path

    @app.post(f"{prefix}/meeting", status_code=201)
    def start():
        thread_id = store.create_thread(
            title="Getting to know you", meeting=True, db_path=path
        )
        return {"thread_id": thread_id}

    @app.get(f"{prefix}/meeting/{{thread_id}}")
    def review(thread_id: str):
        from assistant import owner
        from assistant.today import together

        thread = store.get_thread(thread_id, db_path=path)
        if not thread or not thread.meeting:
            return _result({"meeting": False, "busy": False, "notes": []})
        with service.lock:
            busy = bool(service.pending[thread_id])
        notes = owner.review(path, thread_id) + together.review(path, thread_id)
        return _result({"meeting": True, "busy": busy, "notes": notes})

    @app.get(f"{prefix}/owner")
    def about():
        from assistant import owner

        return _result({"notes": owner.saved(path)})

    @app.post(f"{prefix}/owner/{{note_id}}")
    def decide(note_id: str, choice: Choice):
        from assistant import owner
        from assistant.today import together

        target = together if note_id.startswith("tomorrow-") else owner
        try:
            target.act(path, note_id, choice.model_dump(exclude_none=True))
        except LookupError as exc:
            raise HTTPException(409, "This note has changed. Review it again.") from exc
        except ValueError as exc:
            raise HTTPException(422, "Check the note and try again.") from exc
        return _result({})
