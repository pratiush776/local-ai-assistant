"""The two outputs of a single generation and animation approval."""

import hashlib
import sqlite3

import pytest
import test_pictures
import test_video

from assistant.conversations import attachments
from assistant.media import editing, jobs

picture_engine = test_pictures.picture_engine
video_engine, ffmpeg = test_video.engine, test_video.ffmpeg
db, running = test_video.db, test_video.running
CHAT = "chat-1"
MOTION = "A slow push towards the fox."


@pytest.fixture
def worker(db, picture_engine, video_engine, ffmpeg):
    worker = jobs.Worker(picture_engine.engine, video_engine.video, db_path=db)
    worker.ffmpeg = ffmpeg.path
    return worker


def pair(worker, seconds=2):
    return worker.add_sequence(
        CHAT, "turn-1", test_pictures.FOX, "small", "normal", MOTION, seconds
    )


def test_generated_image_becomes_the_video_first_frame(
    db, worker, picture_engine, video_engine, running
):
    picture, video = pair(worker)
    assert video.n == picture.n + 1
    assert video.source_job_id == picture.id
    assert video.description == MOTION and video.size == "2"
    assert not video.source_ids and not video.source_hashes
    assert "source_job_id" not in jobs.page(picture, db_path=db)
    start = jobs.page(video, db_path=db)
    assert start["source_job_id"] == picture.id and start["ahead"] == 1
    assert "source_ids" not in start
    assert jobs._take(video.id, db) is None

    running(worker)
    done = test_video.ended(video.id, db)
    still = jobs.get(picture.id, db_path=db)
    assert still.state == done.state == "done", (still.error, done.error)
    assert still.attachment_id != done.attachment_id
    assert done.source_ids == (still.attachment_id,)
    assert done.source_hashes == (hashlib.sha256(test_pictures.PNG).hexdigest(),)
    shown = jobs.page(done, db_path=db)
    assert shown["source_job_id"] == picture.id
    assert shown["source_ids"] == [still.attachment_id]
    assert "source_hashes" not in shown
    assert (
        attachments.read(CHAT, still.attachment_id, db_path=db)[0] == test_pictures.PNG
    )
    assert attachments.read(CHAT, done.attachment_id, db_path=db)[1] == "video/mp4"
    [draw] = test_pictures.runs_of(picture_engine)
    [film] = test_video.runs(video_engine.log)
    assert test_pictures.FOX in draw["argv"] and MOTION in film["argv"]
    assert "--image" in film["argv"]  # the fake engine also verifies its frame flags


def test_pair_is_atomic_if_video_cannot_be_enqueued(db, worker):
    with jobs._connect(db) as connection:
        connection.execute(
            """CREATE TRIGGER reject_video BEFORE INSERT ON media_jobs
               WHEN NEW.kind = 'video' BEGIN SELECT RAISE(ABORT, 'rejected'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        pair(worker)
    assert jobs.of_thread(CHAT, db_path=db) == []


def test_unsupported_length_queues_neither_job(db, worker):
    with pytest.raises(ValueError):
        pair(worker, seconds=3)
    assert jobs.of_thread(CHAT, db_path=db) == []


@pytest.mark.parametrize("state", ["cancelled", "failed", "deleted", "restart"])
def test_unfinished_picture_never_animates(db, worker, state):
    picture, video = pair(worker)
    started = jobs._take(picture.id, db)
    assert jobs._take(video.id, db) is None
    if state == "cancelled":
        jobs.cancel(picture.id, db_path=db)
    elif state == "failed":
        jobs._fail(picture.id, jobs.FAILED, 1, db)
    elif state == "deleted":
        jobs.forget(CHAT, db_path=db)
    else:
        assert jobs.fail_unfinished(db_path=db) == 2
    worker._keep(started, test_pictures.PNG, 1)
    assert jobs._take(video.id, db) is None
    assert not (db.parent / attachments.FOLDER / CHAT).exists()
    if state == "deleted":
        assert jobs.of_thread(CHAT, db_path=db) == []
    else:
        stopped = jobs.get(video.id, db_path=db)
        assert stopped.state == ("cancelled" if state == "cancelled" else "failed")
        assert stopped.started_at is None
        if state == "failed":
            assert stopped.error == jobs.VIDEO_NO_PICTURE


def test_cancelling_only_the_animation_preserves_the_picture(db, worker):
    picture, video = pair(worker)
    jobs.cancel(video.id, db_path=db)
    worker._keep(jobs._take(picture.id, db), test_pictures.PNG, 1)
    image, cancelled = jobs.of_thread(CHAT, db_path=db)
    assert image.state == "done" and image.attachment_id
    assert cancelled.state == "cancelled" and not cancelled.source_ids


@pytest.mark.parametrize("changed", ["bytes", "reference", "missing"])
def test_changed_source_cannot_turn_into_text_only_video(
    db, worker, video_engine, running, changed
):
    picture, video = pair(worker)
    worker._keep(jobs._take(picture.id, db), test_pictures.PNG, 1)
    image = jobs.get(picture.id, db_path=db).attachment_id
    if changed == "bytes":
        path = db.parent / attachments.FOLDER / CHAT / image
        path.write_bytes(test_pictures.PNG + b"changed")
    elif changed == "reference":
        with jobs._connect(db) as connection:
            connection.execute(
                "UPDATE media_jobs SET source_ids = '[]', source_hashes = '[]' WHERE id = ?",
                (video.id,),
            )
    else:
        attachments.discard(CHAT, image, db_path=db)
    running(worker)
    ended = test_video.ended(video.id, db)
    assert ended.state == "failed" and ended.error == editing.MISSING
    assert not test_video.runs(video_engine.log)


def test_video_failure_keeps_the_finished_picture(db, worker, running, monkeypatch):
    picture, video = pair(worker)
    worker._keep(jobs._take(picture.id, db), test_pictures.PNG, 1)
    # A late cancellation request for the completed picture leaves its video alone.
    jobs.cancel(picture.id, db_path=db)
    monkeypatch.setenv("FAKE_VIDEO_MODE", "fail")
    running(worker)
    assert test_video.ended(video.id, db).error == jobs.VIDEO_FAILED
    still = jobs.get(picture.id, db_path=db)
    assert still.state == "done"
    assert (
        attachments.read(CHAT, still.attachment_id, db_path=db)[0] == test_pictures.PNG
    )


def test_frame_binding_failure_rolls_back_and_removes_saved_output(
    db, worker, running, video_engine
):
    picture, video = pair(worker)
    with jobs._connect(db) as connection:
        connection.execute(
            """CREATE TRIGGER reject_frame BEFORE UPDATE OF source_ids ON media_jobs
               WHEN NEW.kind = 'video' BEGIN SELECT RAISE(ABORT, 'rejected'); END"""
        )
    running(worker)
    assert test_video.ended(video.id, db).error == jobs.VIDEO_NO_PICTURE
    failed = jobs.get(picture.id, db_path=db)
    assert failed.state == "failed" and not failed.attachment_id
    assert not list((db.parent / attachments.FOLDER / CHAT).iterdir())
    assert not test_video.runs(video_engine.log)
