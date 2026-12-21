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
from assistant.agent import getting_started, introductions
from assistant.conversations import store
from assistant.owner import reflection
from assistant.owner.proposals import Reviews

log = logging.getLogger(__name__)


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["save", "edit", "forget", "undo", "dismiss", "link"]
    revision: int
    text: str | None = Field(default=None, max_length=600)
    space_id: str | None = Field(default=None, max_length=160)


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    guided: bool = False


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int


class Idea(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    text: str = Field(min_length=1, max_length=240)


class Area(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    name: str = Field(min_length=1, max_length=60)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    token: str
    ideas: list[Idea] = Field(max_length=64)
    spaces: list[Area] = Field(max_length=2)


class Finish(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    selected: list[Literal["name", "project", "routine", "preference"]]
    portrait: Selection | None = None
    mode: Literal["now", "overnight", "skip"]


class ReviewTime(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["now", "overnight", "skip"]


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
            getting_started.finish(self.path, thread_id, "declined")
            return
        if getting_started.snapshot(self.path, thread_id):
            # Guided answers are a draft until the review at the end.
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


def install(
    app: FastAPI,
    prefix: str,
    service: Meeting,
    worker: reflection.Worker,
    live,
    onboarding=None,
):
    path = service.path
    reviews = Reviews(path)

    @app.post(f"{prefix}/meeting/{{thread_id}}/portrait")
    def preview(thread_id: str, body: Preview):
        if live.running(thread_id):
            raise HTTPException(409, "Wait for this reply to finish.")
        try:
            return _result(reviews.preview(thread_id, body.revision))
        except LookupError as exc:
            raise HTTPException(409, "Check your latest answers.") from exc

    @app.post(f"{prefix}/owner/rebuild")
    def rebuild():
        try:
            return _result(reviews.preview())
        except LookupError as exc:
            raise HTTPException(409, "This introduction is unavailable.") from exc

    @app.post(f"{prefix}/owner/rebuild/apply")
    def apply_rebuild(body: Selection):
        try:
            reviews.apply(body)
        except LookupError as exc:
            raise HTTPException(409, "Your details changed. Review again.") from exc
        except ValueError as exc:
            raise HTTPException(
                422, "Check the selected ideas and Space names."
            ) from exc
        return _result({})

    @app.post(f"{prefix}/meeting", status_code=201)
    def start(body: Start | None = None):
        guided = bool(body and body.guided)
        thread_id = store.create_thread(
            title="Getting to know you", meeting=True, db_path=path, guided=guided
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
        result = {"meeting": True, "busy": busy, "notes": notes}
        if guide := getting_started.snapshot(path, thread_id):
            if (
                onboarding
                and onboarding.thread_id == thread_id
                and guide["state"] == "active"
            ):
                guide["prompt"] = getting_started.prompt(path, thread_id, guide)
            if onboarding and guide["state"] == "active":
                guide["synthesis"] = True
            result.update(guide=guide, reflection=reflection.status(path, thread_id))
        return _result(result)

    @app.post(f"{prefix}/meeting/{{thread_id}}/finish")
    def finish(thread_id: str, body: Finish):
        from assistant import owner

        if live.hold(thread_id, "saving") != "held":
            raise HTTPException(409, "Wait for this reply to finish.")
        try:
            guide = getting_started.snapshot(path, thread_id)
            required = bool(onboarding and onboarding.thread_id == thread_id)
            if required and guide and guide["state"] == "declined":
                if body.selected or body.mode != "skip" or body.portrait:
                    raise HTTPException(409, "Note taking is off.")
                getting_started.finish(path, thread_id, "declined", complete=True)
                onboarding.thread_id = None
                return _result(reflection.status(path, thread_id))
            if (
                not guide
                or guide["state"] != "active"
                or (required and guide["next"] is not None)
                or guide["revision"] != body.revision
            ):
                raise HTTPException(409, "Check the latest answers before finishing.")
            chosen = set(body.selected)
            if not chosen.issubset({n["kind"] for n in guide["notes"]}):
                raise HTTPException(422, "Check the selected notes.")
            if body.portrait:
                if chosen:
                    raise HTTPException(422, "Review only one set of details.")
                reviews.apply(body.portrait, thread_id, body.revision)
                excluded = set()
            else:
                owner.save_intro(
                    path, thread_id, [n for n in guide["notes"] if n["kind"] in chosen]
                )
                excluded = {
                    n["turn_id"] for n in guide["notes"] if n["kind"] not in chosen
                }
            result = worker.choose(thread_id, body.mode, excluded_turns=excluded)
            getting_started.finish(path, thread_id, complete=required)
            if required:
                onboarding.thread_id = None
            return _result(result)
        except LookupError as exc:
            raise HTTPException(
                409, "The introduction changed. Review it again."
            ) from exc
        except ValueError as exc:
            raise HTTPException(422, "Check the notes you selected.") from exc
        finally:
            live.release(thread_id, gone=False)

    @app.post(f"{prefix}/meeting/{{thread_id}}/review")
    def reschedule(thread_id: str, body: ReviewTime):
        guide = getting_started.snapshot(path, thread_id)
        if not guide or guide["state"] != "finished":
            raise HTTPException(409, "This introduction isn’t available.")
        try:
            return _result(worker.choose(thread_id, body.mode))
        except LookupError as exc:
            raise HTTPException(409, "This introduction changed.") from exc

    @app.get(f"{prefix}/owner")
    def about():
        from assistant import owner

        result = {"notes": owner.saved(path)}
        if onboarding and not onboarding.thread_id:
            result["rebuild"] = True
        if suggestions := reflection.suggestions(path):
            result["suggestions"] = suggestions
        return _result(result)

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
