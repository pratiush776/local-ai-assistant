"""Native editing uses an isolated subprocess with local references. The test
command checks its inputs and paints solid green to expose any mask leakage."""

import io
import json
import sys
import time
from contextlib import contextmanager
from dataclasses import replace

import pytest
from PIL import Image
from test_machine import this_mac
from test_pictures import engine_at

from assistant import machine
from assistant.conversations import attachments
from assistant.media import editing, jobs

THREAD = "a-chat"
CHANGE = "Make the jacket navy blue."
AREA = (0.25, 0.25, 0.75, 0.75)
COMMAND = r"""
import argparse, os, sys, time
from pathlib import Path
from PIL import Image

p = argparse.ArgumentParser()
for option in ("--model", "--base-model", "--width", "--height", "--output-resolution",
               "--steps", "--seed"):
    p.add_argument(option, required=True)
p.add_argument("--image-paths", nargs="+", type=Path, required=True)
p.add_argument("--low-ram", action="store_true", required=True)
for option in ("--mask-image", "--prompt-file", "--output"):
    p.add_argument(option, type=Path, required=True)
a = p.parse_args()
assert os.environ["HF_HUB_OFFLINE"] == "1"
assert a.output.parent.stat().st_mode & 0o077 == 0
assert a.prompt_file.read_text() == "Make the jacket navy blue."
assert a.prompt_file.read_text() not in sys.argv
assert a.base_model == "qwen-image-2.1"
assert a.output_resolution == "512"
assert int(a.width) > int(a.height) and all(int(n)%32==0 for n in (a.width, a.height))
assert a.steps == "40"
assert all(path.parent == a.output.parent for path in a.image_paths)
source, reference = [Image.open(path) for path in a.image_paths]
assert source.size == (80, 40) and not source.getexif()
assert reference.size == (40, 80)
mask = Image.open(a.mask_image)
assert mask.getpixel((0,0)) == 0 and mask.getpixel((mask.width//2, mask.height//2)) == 255
if os.environ.get("EDIT_WAIT"):
    Path(os.environ["EDIT_WAIT"]).touch()
    time.sleep(60)
Image.new("RGB", (int(a.width), int(a.height)), "lime").save(a.output)
"""


def _image(color="red", rotate=False):
    destination = io.BytesIO()
    info = Image.Exif()
    if rotate:
        info[274] = 6
    info[270] = "private"
    Image.new("RGB", (40, 80), color).save(destination, "PNG", exif=info)
    return destination.getvalue()


def _save(db, data):
    return attachments.save(THREAD, data, db_path=db)["id"]


def _read(db, key):
    return attachments.read(THREAD, key, db_path=db)[0]


def _weights(key):
    header = json.dumps({key: {}}).encode()
    return len(header).to_bytes(8, "little") + header + b"weights"


@pytest.fixture
def native(tmp_path):
    command = tmp_path / "mflux-generate-qwen-2.1"
    editor = command.with_name(command.name + "-edit")
    editor.write_text(f"#!{sys.executable}\n" + COMMAND)
    editor.chmod(0o700)
    checkpoint = tmp_path / "qwen-image-2.1-edit-q4"
    for name in ("transformer", "vae", "text_encoder"):
        folder = checkpoint / name
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        (folder / "model.safetensors").write_bytes(_weights("model.visual.blocks.0"))
    processor = checkpoint / "processor"
    processor.mkdir()
    for file in ("tokenizer.json", "preprocessor_config.json"):
        (processor / file).write_text("{}")
    return engine_at(command, tmp_path / "generation")


@contextmanager
def _running(worker):
    worker.start()
    try:
        yield
    finally:
        worker.stop()


def _ended(worker, job):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        result = jobs.get(job.id, db_path=worker.db_path)
        if result.state not in jobs.UNFINISHED:
            return result
        time.sleep(0.02)
    pytest.fail("The edit worker did not finish")


def test_explicit_editor_configuration(tmp_path, monkeypatch):
    path = tmp_path / "test-machine.toml"
    monkeypatch.setenv(machine.PATH_ENV, str(path))
    path.write_text(
        this_mac()
        + """
[pictures.edit]
command = "/engine/edit"
model = "/engine/complete"
base_model = "qwen-image-2.1-turbo"
steps = 8
flags = ["--low-ram"]
"""
    )
    edit = editing.settings(machine.load().pictures)
    assert edit.steps == 8 and edit.flags == ("--low-ram",)
    assert edit.command.name == "edit" and edit.model.name == "complete"
    path.write_text(path.read_text().replace("steps = 8\nflags", "steps = 1\nflags"))
    with pytest.raises(machine.MachineError, match="pictures.edit.steps"):
        machine.load()


def test_incomplete_checkpoints_do_not_offer_generative_edits(native):
    assert jobs.edit_usable(native)
    edit = editing.settings(native)
    assert not jobs.edit_usable(replace(native, edit=replace(edit, model=native.model)))
    tensor = edit.model / "text_encoder/model.safetensors"
    tensor.write_bytes(_weights("layers.0"))
    assert not jobs.edit_usable(native)
    tensor.write_bytes(b"broken")
    assert not jobs.edit_usable(native)
    tensor.write_bytes(_weights("visual.patch_embed"))
    assert jobs.edit_usable(native)
    index = edit.model / "transformer/model.safetensors.index.json"
    index.write_text(json.dumps({"weight_map": {"block": "missing.safetensors"}}))
    assert not jobs.edit_usable(native)
    (index.parent / "missing.safetensors").write_bytes(_weights("block"))
    assert jobs.edit_usable(native)
    (edit.model / "processor/preprocessor_config.json").unlink()
    assert not jobs.edit_usable(native)


def test_precise_edits_keep_original_and_independent_revisions(tmp_path):
    db = tmp_path / "app.db"
    worker = jobs.Worker(None, db_path=db)
    original = _image("orange")
    key = _save(db, original)
    assert jobs.edit_ready(None, "Flip horizontally", [key]) is None
    with pytest.raises(ValueError, match="editing model"):
        worker.add_edit(THREAD, "t0", CHANGE, [key])
    with _running(worker):
        job, _ = worker.add_edit(THREAD, "t1", "Grayscale", [key])
        first = _ended(worker, job)
        job, _ = worker.add_edit(
            THREAD, "t2", "Crop", [first.attachment_id], region=AREA
        )
        second = _ended(worker, job)
    assert first.state == second.state == "done"
    assert second.source_ids == (first.attachment_id,)
    assert second.region == AREA
    assert _read(db, key) == original
    assert Image.open(io.BytesIO(_read(db, first.attachment_id))).size == (40, 80)
    assert Image.open(io.BytesIO(_read(db, second.attachment_id))).size == (20, 40)


def test_native_masked_edit_pins_order_and_preserves_every_other_pixel(
    tmp_path, native
):
    db = tmp_path / "app.db"
    worker = jobs.Worker(native, db_path=db)
    source = _image(rotate=True)
    ids = [_save(db, source), _save(db, _image("blue"))]
    hashes = jobs.source_hashes(THREAD, ids, db_path=db)
    with pytest.raises(ValueError, match="changed"):
        worker.add_edit(THREAD, "wrong", CHANGE, ids[::-1], hashes=hashes)
    with _running(worker):
        job, _ = worker.add_edit(THREAD, "t1", CHANGE, ids, hashes=hashes, region=AREA)
        result = _ended(worker, job)
    assert result.state == "done", result.error
    page = jobs.page(result, db_path=db)
    assert page["source_ids"] == ids and "source_hashes" not in page
    assert result.source_hashes == hashes
    assert _read(db, ids[0]) == source
    image = Image.open(io.BytesIO(_read(db, result.attachment_id)))
    assert image.size == (80, 40) and not image.getexif()
    for y in range(40):
        for x in range(80):
            expected = (0, 255, 0) if 20 <= x < 60 and 10 <= y < 30 else (255, 0, 0)
            assert image.getpixel((x, y))[:3] == expected
    assert not list((tmp_path / jobs.SCRATCH).iterdir())


def test_bad_sources_and_changed_bytes_cannot_be_edited(tmp_path):
    db = tmp_path / "app.db"
    worker = jobs.Worker(None, db_path=db)
    key = _save(db, _image())
    malformed = _save(db, b"\x89PNG\r\n\x1a\n")
    for ids in [[], ["../elsewhere"], [key, key], [malformed]]:
        with pytest.raises(ValueError):
            jobs.source_hashes(THREAD, ids, db_path=db)
    with pytest.raises(ValueError):
        worker.add_edit("other", "t1", "darken", [key])
    with pytest.raises(ValueError):
        worker.add_edit(THREAD, "t1", "darken", [key], region=(0, 1, 1, 0))
    job, _ = worker.add_edit(THREAD, "t2", "darken", [key])
    (tmp_path / attachments.FOLDER / THREAD / key).write_bytes(_image("blue"))
    with _running(worker):
        result = _ended(worker, job)
    assert result.state == "failed" and result.error == editing.MISSING
    assert result.attachment_id is None


def test_cancellation_removes_private_copies_and_keeps_queue_usable(
    tmp_path, native, monkeypatch
):
    db = tmp_path / "app.db"
    worker = jobs.Worker(native, db_path=db)
    ids = [_save(db, _image(rotate=True)), _save(db, _image("blue"))]
    marker = tmp_path / "started"
    monkeypatch.setenv("EDIT_WAIT", str(marker))
    with _running(worker):
        job, _ = worker.add_edit(THREAD, "t1", CHANGE, ids, region=AREA)
        until = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.05)
        assert marker.exists()
        assert jobs.cancel(job.id, db_path=db).state == "cancelled"
        later, _ = worker.add_edit(THREAD, "t2", "Grayscale", [ids[0]])
        assert _ended(worker, later).state == "done"
    assert not list((tmp_path / jobs.SCRATCH).iterdir())
    assert not jobs.get(job.id, db_path=db).attachment_id


def test_timeout_and_restart_are_specific_to_an_edit(tmp_path, native, monkeypatch):
    db = tmp_path / "app.db"
    worker = jobs.Worker(native, db_path=db)
    source = _image(rotate=True)
    ids = [_save(db, source), _save(db, _image("blue"))]
    waiting, _ = worker.add_edit(THREAD, "t1", CHANGE, ids, region=AREA)
    assert jobs.fail_unfinished(db_path=db) == 1
    assert jobs.get(waiting.id, db_path=db).error == jobs.EDIT_RESTARTED
    monkeypatch.setenv("EDIT_WAIT", str(tmp_path / "started"))
    monkeypatch.setattr(jobs, "EDIT_LIMIT_SECONDS", 0.05)
    with _running(worker):
        job, _ = worker.add_edit(THREAD, "t2", CHANGE, ids, region=AREA)
        result = _ended(worker, job)
    assert result.error == jobs.EDIT_TOO_LONG
    assert jobs.said(result) == jobs.EDIT_TOO_LONG
    assert _read(db, ids[0]) == source
    assert not list((tmp_path / jobs.SCRATCH).iterdir())
