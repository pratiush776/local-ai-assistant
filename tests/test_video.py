"""Making a video: a job of the media worker (`media.jobs`), made in pieces by the video
engine, joined with ffmpeg and saved as a file of its chat; and the machine file's
`[video]` section that installs the engine.

The engine is `tests/fake_video_engine.py`, run through a small executable that stands
in for the engine environment's Python. ffmpeg is the Mac's own where the test joins
real pieces (skipped when it is not there), else a fake that logs its command lines and
writes a few bytes of MP4. Nothing reaches a model server or the real engine.
"""

import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from assistant import machine
from assistant.conversations import attachments
from assistant.media import editing, jobs

TESTS = Path(__file__).resolve().parent
OTTER = "a sea otter floating on its back, gentle ripples"

FAKE_FFMPEG = """#!{python}
import json, os, sys
with open(os.environ["FAKE_FFMPEG_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_FFMPEG_FAIL"):
    print("Error while filtering: it broke", file=sys.stderr)
    sys.exit(1)
with open(sys.argv[-1], "wb") as out:
    out.write(b"\\x00\\x00\\x00\\x18ftypisom\\x00\\x00\\x02\\x00isomiso2" + b"\\x00" * 64)
"""


def executable(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def db(tmp_path):
    return tmp_path / "data" / "app.db"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """The fake engine, behind a stand-in for its environment's Python, with a model
    folder, small pieces (2 seconds of 8 frames a second, 9 frames carried) and the log
    of its runs."""
    (tmp_path / "video-engine").mkdir()
    python = executable(
        tmp_path / "video-engine" / "python",
        f'#!/bin/sh\nexec "{sys.executable}" "{TESTS / "fake_video_engine.py"}" "$@"\n',
    )
    pack = tmp_path / "pack"
    pack.mkdir()
    video = machine.Video(
        python=python,
        model=pack,
        width=64,
        height=48,
        fps=8,
        piece_seconds=2,
        carry_frames=9,
        lengths=(2, 4, 5),
    )
    log = tmp_path / "video-engine.log"
    log.touch()
    monkeypatch.setenv("FAKE_VIDEO_LOG", str(log))
    monkeypatch.delenv("FAKE_VIDEO_MODE", raising=False)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)  # the app adds it
    return SimpleNamespace(video=video, log=log)


@pytest.fixture
def ffmpeg(tmp_path, monkeypatch):
    """The fake ffmpeg and the log of its command lines; the engine writes a few bytes
    of MP4."""
    log = tmp_path / "ffmpeg.log"
    log.touch()
    monkeypatch.setenv("FAKE_FFMPEG_LOG", str(log))
    monkeypatch.setenv("FAKE_VIDEO_PLAIN", "1")
    path = executable(tmp_path / "ffmpeg", FAKE_FFMPEG.format(python=sys.executable))
    return SimpleNamespace(path=str(path), log=log)


def runs(log: Path) -> list:
    return [json.loads(line) for line in log.read_text().splitlines()]


def worker_for(engine, db, ffmpeg=None) -> jobs.Worker:
    worker = jobs.Worker(None, engine.video, db_path=db)
    if ffmpeg is not None:
        worker.ffmpeg = ffmpeg.path
    return worker


def until(condition, what, seconds=20.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def ended(job_id, db) -> jobs.Job:
    until(
        lambda: (
            jobs.get(job_id, db_path=db) is None
            or jobs.get(job_id, db_path=db).state not in jobs.UNFINISHED
        ),
        "the job to end",
    )
    return jobs.get(job_id, db_path=db)


def scratch_is_empty(db) -> bool:
    folder = db.parent / jobs.SCRATCH
    return not folder.exists() or list(folder.iterdir()) == []


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def running():
    """Start a worker; every worker started is stopped after the test."""
    started = []

    def start(worker):
        worker.start()
        started.append(worker)
        return worker

    yield start
    for worker in started:
        worker.stop()


# ---------- the pieces and their command lines ----------


def _portrait() -> bytes:
    image = Image.new("RGB", (64, 32), "orange")
    image.paste("red", (0, 0, 1, 32))
    image.paste("blue", (63, 0, 64, 32))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "private metadata"
    data = io.BytesIO()
    image.save(data, "PNG", exif=exif)
    return data.getvalue()


def test_frame_fits_whole_oriented_source_with_no_metadata(tmp_path):
    path = tmp_path / "first.png"
    assert editing.video_frame(_portrait(), path, 64, 48) == (48, 64)
    with Image.open(path) as frame:
        assert frame.mode == "RGB" and not frame.getexif()
        assert frame.size == (48, 64)
        # The upright picture spans 32 pixels and retains both extreme edges.
        assert frame.getpixel((24, 0)) == (255, 0, 0)
        assert frame.getpixel((24, 63)) == (0, 0, 255)
        assert frame.getpixel((7, 2)) == frame.getpixel((40, 2)) == (24, 24, 24)
        assert frame.getpixel((8, 2)) == frame.getpixel((39, 2)) == (255, 165, 0)


def test_only_first_piece_is_anchored_to_the_approved_picture(
    engine, ffmpeg, db, running
):
    worker = running(worker_for(engine, db, ffmpeg))
    source = _portrait()
    key = attachments.save("chat-1", source, db_path=db)["id"]
    hashes = jobs.source_hashes("chat-1", [key], db_path=db)
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4, source_ids=[key], hashes=hashes)
    done = ended(job.id, db)
    assert done.state == "done", done.error
    assert done.source_hashes == hashes and not done.is_edit
    page = jobs.page(done, db_path=db)
    assert page["kind"] == "video" and page["source_ids"] == [key]
    assert page["attachment"]["kind"] == "video" and "source_hashes" not in page
    assert page["said"] in jobs.SAID_DONE[jobs.VIDEO]
    first, second = runs(engine.log)
    args = first["argv"]
    assert args[args.index("--image") + 1] == str(
        db.parent / jobs.SCRATCH / job.id / "first.png"
    )
    assert args[args.index("-H") + 1] == "64" and args[args.index("-W") + 1] == "48"
    assert "--image" not in second["argv"]
    assert attachments.read("chat-1", key, db_path=db)[0] == source
    until(lambda: scratch_is_empty(db), "the input copy to go")


def test_an_invalid_or_replaced_picture_never_falls_back_to_text_video(
    engine, ffmpeg, db, running
):
    worker = worker_for(engine, db, ffmpeg)
    key = attachments.save("chat-1", _portrait(), db_path=db)["id"]
    for thread, ids, hashes in (
        ("chat-1", [key, key], None),
        ("chat-2", [key], None),
        ("chat-1", [key], ["stale"]),
        ("chat-1", [], ["stale"]),
    ):
        with pytest.raises(ValueError):
            worker.add_video(thread, "t1", OTTER, 4, source_ids=ids, hashes=hashes)
    job, _ = worker.add_video("chat-1", "t2", OTTER, 4, source_ids=[key])
    (db.parent / attachments.FOLDER / "chat-1" / key).write_bytes(
        _portrait() + b"changed"
    )
    running(worker)
    failed = ended(job.id, db)
    assert failed.error == editing.MISSING and failed.state == "failed"
    assert failed.attachment_id is None and not runs(engine.log)
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


def test_a_video_is_made_in_pieces_each_continuing_from_the_end_of_the_last(
    engine, ffmpeg, db, running
):
    worker = running(worker_for(engine, db, ffmpeg))
    job, ahead = worker.add_video("chat-1", "t1", OTTER, 5)
    assert (job.kind, job.size, job.steps, job.stage, ahead) == (
        "video",
        "5",
        33,
        "waiting",
        0,
    )

    done = ended(job.id, db)

    assert done.state == "done" and done.step == done.steps == 33
    assert done.done_line in jobs.SAID_DONE[jobs.VIDEO]
    assert jobs.said(done) == done.done_line
    assert len(done.step_ends) == 33 and list(done.step_ends) == sorted(done.step_ends)
    first, second, third = runs(engine.log)
    folder = str(db.parent / jobs.SCRATCH / job.id)
    pack, seed = str(engine.video.model), str(job.seed)
    assert first["argv"] == [
        str(jobs.VIDEO_CODE),
        "generate",
        "--distilled",
        "--low-ram",
        "--model",
        pack,
        "-p",
        OTTER,
        "-H",
        "48",
        "-W",
        "64",
        "-f",
        "17",  # 2 seconds of 8 frames, and one: on the engine's 8k+1 grid
        "--frame-rate",
        "8",
        "--seed",
        seed,
        "-o",
        f"{folder}/piece-1.mp4",
    ]
    for n, run in ((2, second), (3, third)):
        assert run["argv"] == [
            str(jobs.VIDEO_CODE),
            "extend",
            "--distilled",
            "--low-ram",
            "--model",
            pack,
            "-p",
            OTTER,
            "-v",
            f"{folder}/tail-{n}.mp4",
            "--extend-frames",
            "2",  # 16 frames: 2 of the engine's own
            "--seed",
            seed,
            "-o",
            f"{folder}/piece-{n}.mp4",
        ]
    assert {run["offline"] for run in (first, second, third)} == {"1"}
    cut_one, cut_two, joining = runs(ffmpeg.log)
    # the last 9 frames of each piece's own: of 17 from frame 8, of 9 + 16 from frame 16
    assert cut_one[cut_one.index("-i") + 1] == f"{folder}/piece-1.mp4"
    assert "select=gte(n\\,8),setpts=PTS-STARTPTS" in cut_one
    assert "atrim=start=1.000000,asetpts=PTS-STARTPTS" in cut_one
    assert cut_one[-1] == f"{folder}/tail-2.mp4"
    assert cut_two[cut_two.index("-i") + 1] == f"{folder}/piece-2.mp4"
    assert "select=gte(n\\,16),setpts=PTS-STARTPTS" in cut_two
    assert cut_two[-1] == f"{folder}/tail-3.mp4"
    assert [joining[i + 1] for i, part in enumerate(joining) if part == "-i"] == [
        f"{folder}/piece-{n}.mp4" for n in (1, 2, 3)
    ]
    graph = joining[joining.index("-filter_complex") + 1]
    assert "[1:v]trim=start_frame=9:end_frame=25" in graph
    assert (
        "[1:a]apad,atrim=start=1.025000:end=3.125000" in graph
    )  # 0.1 s before its own
    assert graph.count("acrossfade=d=0.1") == 2
    assert "trim=end_frame=40" in graph and "atrim=end=5," in graph
    # saved as a video of the chat
    saved = jobs.attachment(done)
    assert saved == {
        "id": done.attachment_id,
        "kind": "video",
        "media_type": "video/mp4",
    }
    data, kind = attachments.read("chat-1", done.attachment_id, db_path=db)
    assert kind == "video/mp4" and data[4:8] == b"ftyp"
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


@pytest.mark.parametrize(("seconds", "pieces"), [(2, 1), (4, 2), (5, 3)])
def test_the_pieces_are_the_length_over_the_piece_rounded_up(engine, seconds, pieces):
    assert jobs.pieces(seconds, engine.video) == pieces
    assert jobs.pieces(30, replace(engine.video, piece_seconds=4)) == 8


def test_only_the_lengths_the_engine_offers_are_made(engine, db):
    worker = worker_for(engine, db)
    with pytest.raises(ValueError):
        worker.add_video("chat-1", "t1", OTTER, 3)
    with pytest.raises(ValueError):
        jobs.Worker(None, db_path=db).add_video("chat-1", "t1", OTTER, 4)
    assert jobs.of_thread("chat-1", db_path=db) == []


# ---------- how far it is ----------

REAL_LINES = (
    "[Loading text encoder (Gemma)] ...\n[Loading text encoder (Gemma)] done in 4.6s\n"
    "[Encoding prompt] ...\n"
)


@pytest.mark.parametrize(
    ("printed", "step", "stage"),
    [
        ("", 0, "reading"),
        (REAL_LINES, 0, "reading"),
        (REAL_LINES + "[Loading transformer (t.safetensors)] ...\n", 0, "drawing"),
        (
            REAL_LINES + "[estimate] denoising: 8 steps x 1 passes\n"
            "Denoising:   0%|  | 0/8 [00:00<?, ?it/s]\r"
            "Denoising:  12%|# | 1/8 [00:06<00:48,  6.87s/it]\n"
            "[estimate] denoising: ~41 s remaining (6.8 s/forward) (refined)\n"
            "Denoising:  12%|# | 1/8 [00:13<00:48,  6.87s/it]\r"
            "Denoising:  38%|# | 3/8 [00:20<00:34,  6.83s/it]",
            3,
            "drawing",
        ),
        (
            (
                "Denoising: 100%|##| 8/8 [00:54<00:00,  6.84s/it]\n"
                "[estimate] denoising: 3 steps x 1 passes\n"
                "Denoising:   0%|  | 0/3 [00:00<?, ?it/s]"
            ),
            8,
            "sharpening",
        ),
        ("Denoising:  67%|##| 2/3 [00:41<00:20, 20.69s/it]\r", 10, "sharpening"),
        (
            (
                "Denoising: 100%|##| 3/3 [01:01<00:00, 20.51s/it]\n"
                "[Loading decoders (VAE + audio + vocoder)] ...\n"
                "[Decoding video + audio + muxing] ...\n"
                "[vae-decode tiling] frames=72/16 est. 8.8 GB budget=9.0 GB\n"
            ),
            11,
            "sound",
        ),
    ],
)
def test_a_pieces_step_and_stage_are_read_from_the_engines_lines(
    tmp_path, printed, step, stage
):
    output = tmp_path / "output.txt"
    output.write_text(printed)
    assert jobs._piece_progress(output) == (step, stage)


def test_the_stage_and_the_step_follow_the_engine_across_the_pieces(
    engine, ffmpeg, db, running, monkeypatch
):
    monkeypatch.setenv("FAKE_VIDEO_PAUSE", "0.05")
    monkeypatch.setattr(jobs, "POLL_SECONDS", 0.01)  # every stage is seen
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4)
    seen = []

    def look():
        now = jobs.get(job.id, db_path=db)
        shown = jobs.page(now, db_path=db)
        seen.append((shown["step"], shown["stage"], shown["piece"], now.state))
        return now.state not in jobs.UNFINISHED

    until(look, "the video")

    steps = [step for step, *_ in seen]
    assert steps == sorted(steps) and steps[-1] == 22
    stages = [stage for _, stage, _, state in seen if state == "working"]
    for each in ("reading", "drawing", "sharpening", "sound"):
        assert each in stages
    assert stages.index("drawing") < stages.index("sharpening") < stages.index("sound")
    # the second piece reads its description again, after the first one's sound
    assert "reading" in stages[stages.index("sound") :]
    pieces = [piece for _, _, piece, state in seen if state == "working"]
    assert pieces == sorted(pieces) and set(pieces) == {1, 2}
    assert {(step, piece) for step, _, piece, _ in seen if step in (10, 12)} <= {
        (10, 1),
        (12, 2),
    }
    page = jobs.page(jobs.get(job.id, db_path=db), db_path=db)
    assert (page["kind"], page["length_s"], page["pieces"], page["piece"]) == (
        "video",
        4,
        2,
        2,
    )
    assert page["stage"] == "joining"  # the last stage it was in: it is done


# ---------- stopping it ----------


def test_a_job_cancelled_between_pieces_never_starts_the_next(
    engine, ffmpeg, db, running, monkeypatch
):
    cut = jobs._cut

    def cancelled_meanwhile(piece, tail, start, video, *, ffmpeg):
        cut(piece, tail, start, video, ffmpeg=ffmpeg)
        jobs.cancel(job.id, db_path=db)

    started = []
    popen = jobs.subprocess.Popen

    def starting(command, **options):
        if command[1] == str(jobs.VIDEO_CODE):  # the engine, not ffmpeg
            started.append(command[2])
        return popen(command, **options)

    monkeypatch.setattr(jobs, "_cut", cancelled_meanwhile)
    monkeypatch.setattr(jobs.subprocess, "Popen", starting)
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4)

    assert ended(job.id, db).state == "cancelled"
    until(lambda: scratch_is_empty(db), "the scratch folder to go")
    assert started == ["generate"]  # the next piece's engine was never started
    assert len(runs(engine.log)) == 1
    assert not (db.parent / "attachments" / "chat-1").exists()


@pytest.mark.parametrize("how", ["cancel", "delete"])
def test_a_job_stopped_during_a_piece_stops_its_engine_and_leaves_nothing(
    engine, ffmpeg, db, running, monkeypatch, how
):
    monkeypatch.setenv("FAKE_VIDEO_MODE", "hang-extend")
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4)
    until(lambda: jobs.get(job.id, db_path=db).step >= 12, "the second piece")

    if how == "cancel":
        jobs.cancel(job.id, db_path=db)
    else:
        jobs.forget("chat-1", db_path=db)
        attachments.remove("chat-1", db_path=db)
    until(lambda: scratch_is_empty(db), "the scratch folder to go")

    _first, second = runs(engine.log)
    until(lambda: not alive(second["pid"]), "the engine to stop")
    after = jobs.get(job.id, db_path=db)
    assert after is None if how == "delete" else after.state == "cancelled"
    assert not (db.parent / "attachments" / "chat-1").exists()


# ---------- failing ----------


@pytest.mark.parametrize(
    ("mode", "said"), [("fail", jobs.VIDEO_FAILED), ("oom", jobs.VIDEO_NO_MEMORY)]
)
def test_an_engine_that_fails_fails_the_job_with_a_sentence(
    engine, ffmpeg, db, running, monkeypatch, caplog, mode, said
):
    monkeypatch.setenv("FAKE_VIDEO_MODE", mode)
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4)

    failed = ended(job.id, db)

    assert (failed.state, failed.error, failed.attachment_id) == ("failed", said, None)
    assert "exit 1" in caplog.text  # the engine's own lines go to the log
    assert ("RuntimeError: it broke" in caplog.text) == (mode == "fail")
    assert len(runs(engine.log)) == 1
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


def test_ffmpeg_that_fails_fails_the_job(
    engine, ffmpeg, db, running, monkeypatch, caplog
):
    monkeypatch.setenv("FAKE_FFMPEG_FAIL", "1")
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 4)

    failed = ended(job.id, db)

    assert (failed.state, failed.error) == ("failed", jobs.VIDEO_FAILED)
    assert "it broke" in caplog.text
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


def test_a_piece_past_its_time_limit_is_stopped_and_failed(
    engine, ffmpeg, db, running, monkeypatch
):
    monkeypatch.setenv("FAKE_VIDEO_MODE", "hang")
    monkeypatch.setattr(jobs, "PIECE_LIMIT_SECONDS", 1)
    worker = running(worker_for(engine, db, ffmpeg))
    job, _ = worker.add_video("chat-1", "t1", OTTER, 2)

    failed = ended(job.id, db)

    assert (failed.state, failed.error) == ("failed", jobs.VIDEO_FAILED)
    [run] = runs(engine.log)
    until(lambda: not alive(run["pid"]), "the engine to stop")
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


def test_a_restart_fails_the_unfinished_with_their_own_sentence_and_empties_scratch(db):
    picture, _ = jobs.make("chat-1", "t1", "a fox", "small", 8, db_path=db)
    video, _ = jobs.make("chat-1", "t1", OTTER, "8", 22, db_path=db, kind=jobs.VIDEO)
    jobs._take(picture.id, db)  # the picture was working
    left = db.parent / jobs.SCRATCH / picture.id
    left.mkdir(parents=True)
    (left / "piece-1.mp4").write_bytes(b"a piece")

    assert jobs.fail_unfinished(db_path=db) == 2

    assert jobs.get(picture.id, db_path=db).error == jobs.RESTARTED
    assert jobs.get(video.id, db_path=db).error == jobs.VIDEO_RESTARTED
    assert not (db.parent / jobs.SCRATCH).exists()


# ---------- the joined video ----------


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="needs ffmpeg and ffprobe",
)
@pytest.mark.parametrize(
    ("seconds", "from_picture"), [(2, False), (5, False), (4, True)]
)
def test_the_joined_video_is_exactly_the_length_asked_for(
    engine, db, running, monkeypatch, tmp_path, seconds, from_picture
):
    monkeypatch.delenv("FAKE_VIDEO_PLAIN", raising=False)
    worker = running(worker_for(engine, db))
    ids = (
        [attachments.save("chat-1", _portrait(), db_path=db)["id"]]
        if from_picture
        else []
    )
    job, _ = worker.add_video("chat-1", "t1", OTTER, seconds, source_ids=ids)

    done = ended(job.id, db)

    assert done.state == "done", done.error
    # each next piece continued from the 9 frames cut from the one before
    assert [run["carried"] for run in runs(engine.log)][1:] == [9] * (
        jobs.pieces(seconds, engine.video) - 1
    )
    data, _ = attachments.read("chat-1", done.attachment_id, db_path=db)
    clip = tmp_path / "joined.mp4"
    clip.write_bytes(data)
    probed = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-count_frames",
                "-show_entries",
                "stream=codec_type,nb_read_frames,duration,width,height",
                "-of",
                "json",
                str(clip),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    streams = {stream["codec_type"]: stream for stream in probed["streams"]}
    if from_picture:
        assert (streams["video"]["width"], streams["video"]["height"]) == (48, 64)
    assert int(streams["video"]["nb_read_frames"]) == seconds * engine.video.fps
    assert abs(float(streams["audio"]["duration"]) - seconds) < 0.05
    until(lambda: scratch_is_empty(db), "the scratch folder to go")


# ---------- a chat's files ----------


def test_a_video_is_kept_as_a_file_of_its_chat_but_never_uploaded_or_carried(db):
    mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 16
    assert attachments.media_type(mp4) == "video/mp4"
    assert "video/mp4" not in attachments.ACCEPTED  # what a person may upload
    saved = attachments.save("chat-1", mp4, db_path=db)
    assert (saved["kind"], saved["media_type"]) == ("video", "video/mp4")
    # a message names only files a person may upload
    assert attachments.described("chat-1", [saved["id"]], db_path=db) is None
    shown = {"id": saved["id"], "kind": "video", "media_type": "video/mp4"}
    picture = {"id": "0" * 32, "kind": "image", "media_type": "image/png"}
    assert attachments.pictures([shown, picture]) == [picture]  # the model sees these


def test_a_table_made_before_jobs_had_a_stage_gains_the_column(db):
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as old, old:
        old.execute("""
            CREATE TABLE media_jobs (
                n             INTEGER PRIMARY KEY AUTOINCREMENT,
                id            TEXT NOT NULL UNIQUE,
                thread_id     TEXT NOT NULL,
                turn_id       TEXT NOT NULL,
                kind          TEXT NOT NULL,
                description   TEXT NOT NULL,
                size          TEXT NOT NULL,
                seed          INTEGER NOT NULL,
                state         TEXT NOT NULL,
                step          INTEGER NOT NULL DEFAULT 0,
                steps         INTEGER NOT NULL,
                step_ends     TEXT NOT NULL DEFAULT '[]',
                made_at       TEXT NOT NULL,
                started_at    TEXT,
                ended_at      TEXT,
                seconds       REAL,
                attachment_id TEXT,
                error         TEXT
            )
        """)
        old.execute(
            "INSERT INTO media_jobs (id, thread_id, turn_id, kind, description, size, "
            "seed, state, steps, made_at) VALUES ('old', 'chat-1', 't1', 'picture', "
            "'a fox', 'small', 7, 'waiting', 8, '2026-12-07T10:00:00+00:00')"
        )

    assert jobs.get("old", db_path=db).stage == "waiting"
    jobs.get("old", db_path=db)  # opened again: the column is not added twice
    with closing(sqlite3.connect(db)) as opened:
        columns = [row[1] for row in opened.execute("PRAGMA table_info(media_jobs)")]
    assert columns.count("stage") == 1


# ---------- the machine file's [video] ----------

VIDEO_SECTION = """
[video]
python = "/engine/.venv/bin/python"
model = "/engine/pack"
width = 512
height = 320
fps = 24
piece_seconds = 4
carry_frames = 25
lengths = [4, 8, 15, 30]
"""


@pytest.fixture
def named(tmp_path, monkeypatch):
    file = tmp_path / "machine.toml"
    monkeypatch.setenv(machine.PATH_ENV, str(file))

    def write(text: str) -> Path:
        file.write_text(text)
        return file

    return write


def refused(named, text: str) -> str:
    file = named(text)
    with pytest.raises(machine.MachineError) as raised:
        machine.load()
    said = str(raised.value)
    assert "\n" not in said and said.endswith(".")
    return said.replace(str(file), "FILE")


def test_the_video_section_is_read(named):
    named(VIDEO_SECTION)
    assert machine.load() == machine.Machine(
        video=machine.Video(
            python=Path("/engine/.venv/bin/python"),
            model=Path("/engine/pack"),
            width=512,
            height=320,
            fps=24,
            piece_seconds=4,
            carry_frames=25,
            lengths=(4, 8, 15, 30),
        )
    )
    named("")
    assert machine.load().video is None  # left out: video is not installed


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (
            ("fps = 24", "fps = 24\nframes = 97"),
            "The machine file FILE has a key it can not have: video.frames.",
        ),
        (
            ("width = 512", 'width = "512"'),
            (
                "In the machine file FILE, video.width must be a whole number above 0, "
                "not '512'."
            ),
        ),
        (
            ("carry_frames = 25", "carry_frames = 0"),
            (
                "In the machine file FILE, video.carry_frames must be a whole number above "
                "0, not 0."
            ),
        ),
        (
            ("lengths = [4, 8, 15, 30]", 'lengths = [4, "8"]'),
            (
                "In the machine file FILE, video.lengths must be a list of whole numbers "
                "above 0, not [4, '8']."
            ),
        ),
        (
            ("lengths = [4, 8, 15, 30]", "lengths = []"),
            (
                "In the machine file FILE, video.lengths must be a list of whole numbers "
                "above 0, not []."
            ),
        ),
        (
            ('model = "/engine/pack"\n', ""),
            "In the machine file FILE, video.model is missing: it must be text.",
        ),
        (
            ("lengths = [4, 8, 15, 30]\n", ""),
            (
                "In the machine file FILE, video.lengths is missing: it must be a list of "
                "whole numbers above 0."
            ),
        ),
    ],
)
def test_a_wrong_video_section_is_refused_in_one_sentence(named, change, sentence):
    assert refused(named, VIDEO_SECTION.replace(*change, 1)) == sentence


def test_video_is_usable_only_with_its_python_its_pack_and_ffmpeg(
    engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(jobs.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert jobs.video_usable(engine.video)
    with monkeypatch.context() as patched:
        patched.setattr(jobs.shutil, "which", lambda name: None)
        assert not jobs.video_usable(engine.video)
    assert not jobs.video_usable(replace(engine.video, python=tmp_path / "none"))
    assert not jobs.video_usable(replace(engine.video, model=tmp_path / "none"))
