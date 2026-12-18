"""Making a picture: the tool `make_picture` (`tools.pictures`), the jobs that draw it in
the background (`media.jobs`), and what the web app's calls read of them (web/API.md,
"Making a picture").

The picture engine is a fake: a small script written into the test's folder that takes
the real engine's flags, prints the real engine's progress line for each step with a
short pause, then writes a real PNG, and can be told to fail, to hang, or to print an out-of-memory line. The model is
scripted; every test has its own database. Nothing reaches a model server or the real
picture engine.
"""

import json
import os
import sqlite3
import stat
import struct
import sys
import threading
import time
import zlib
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import (
    FakeModelServer,
    Stalled,
    final,
    piece,
    reply,
    tool_call,
)
from fastapi.testclient import TestClient

from assistant import machine
from assistant.agent import engine, security
from assistant.api import app as api
from assistant.api import runs
from assistant.conversations import record, titles
from assistant.conversations import store as conversations
from assistant.media import jobs
from assistant.models import gateway
from assistant.today import chat_context
from assistant.tools import pictures, registry, videos
from assistant.tools.tool import Tool
from assistant.trace import recorder

# The engine's own read-ahead: the app's start-up here (`start`) puts a stand-in in its
# place.
READ_AHEAD = engine.read_ahead
HERE = "http://127.0.0.1:8000"
FOX = "a red fox asleep in the snow, watercolour"
# What Splash says before the card when the model wrote no words of its own.
WROTE_PROMPT = "I wrote a prompt for your picture. Have a look before I draw it."
JOB_KEYS = {
    "id",
    "kind",
    "state",
    "step",
    "steps",
    "elapsed_s",
    "ahead",
    "size",
    "description",
    "attachment",
    "error",
    "held",
    "said",
}


def _png() -> bytes:
    """A real PNG of one white pixel."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\xff\xff")
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", pixels)
        + chunk(b"IEND", b"")
    )


PNG = _png()

FAKE_ENGINE = """#!{python}
import argparse, json, os, sys, time
from pathlib import Path

parser = argparse.ArgumentParser()
for flag in ("--model", "--base-model", "--scheduler", "--guidance",
             "--steps", "--seed", "--width", "--height", "--output"):
    parser.add_argument(flag, required=True)
prompt = parser.add_mutually_exclusive_group(required=True)
prompt.add_argument("--prompt")
prompt.add_argument("--prompt-file", type=Path)
parser.add_argument("--no-exif", action="store_true")
parser.add_argument("--lora", nargs=2, required=True)
for flag in ("--no-bake-lora", "--low-ram"):
    parser.add_argument(flag, action="store_true", required=True)
args = parser.parse_args()
if args.prompt_file:
    assert args.no_exif and args.prompt_file.read_text(encoding="utf-8")
mode = os.environ.get("FAKE_ENGINE_MODE", "")
pause = float(os.environ.get("FAKE_ENGINE_PAUSE", "0.02"))
with open(os.environ["FAKE_ENGINE_LOG"], "a") as log:
    log.write(json.dumps({{
        "argv": sys.argv[1:], "pid": os.getpid(), "began": time.time(),
        "offline": os.environ.get("HF_HUB_OFFLINE"),
        "code": os.environ.get("PYTHONPATH"),
    }}) + "\\n")
picture = bytes.fromhex("{png}")
total = int(args.steps)
print("Loading 2 files: 100%|##########| 2/2 [00:00<00:00]", file=sys.stderr)
for k in range(total + 1):
    if mode == "hang" and k == 2:
        while True:
            time.sleep(1)
    # the real engine's progress line, rewritten in place as each step ends
    sys.stderr.write(f"\\r {{100 * k // total:3d}}%|###       | {{k}}/{{total}} [00:01<00:07,  1.00s/it]")
    sys.stderr.flush()
    time.sleep(pause)
if mode == "fail":
    print("Traceback (most recent call last):\\nRuntimeError: it broke")
    sys.exit(1)
if mode == "oom":
    print("[METAL] Command buffer execution failed: Insufficient Memory "
          "(00000008:kIOGPUCommandBufferCallbackErrorOutOfMemory)")
    sys.exit(1)
Path(args.output).write_bytes(picture)
"""


def engine_at(command: Path, model: Path) -> machine.Pictures:
    """The picture engine at `command`, drawing with the model folder `model`, as this
    Mac's machine file has the rest of it."""
    return machine.Pictures(
        command=command,
        model=model,
        base_model="qwen-image-2.1",
        schedule="plain_shift.PlainShift",
        addon_flags=("--no-bake-lora",),
        flags=("--guidance", "1", "--low-ram"),
        qualities={
            "quick": machine.Quality(steps=4, addon="turbo-4step.safetensors"),
            "normal": machine.Quality(steps=8, addon="turbo-8step.safetensors"),
        },
        sizes={"small": 512, "medium": 768, "large": 1024},
    )


QUALITIES = engine_at(Path("draw"), Path("model")).qualities


@pytest.fixture(autouse=True)
def _qualities_of_this_mac(monkeypatch):
    """The lines of the started pictures name a job's quality by the qualities of the
    engine the tool was made for: this Mac's, in every test, also one that makes no
    tool."""
    monkeypatch.setattr(pictures, "_qualities", QUALITIES)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def picture_engine(tmp_path, monkeypatch):
    """The fake engine, executable, with a model folder that holds the add-ons, and the
    log of its runs (one JSON line each)."""
    path = tmp_path / "engine" / "draw"
    path.parent.mkdir()
    model = tmp_path / "model"
    model.mkdir()
    engine_ = engine_at(path, model)
    for quality in engine_.qualities.values():
        (model / quality.addon).write_bytes(b"add-on")
    path.write_text(FAKE_ENGINE.format(python=sys.executable, png=PNG.hex()))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "engine.log"
    log.touch()
    monkeypatch.setenv("FAKE_ENGINE_LOG", str(log))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)  # the app adds it
    return SimpleNamespace(engine=engine_, log=log)


def runs_of(engine_) -> list[dict]:
    return [json.loads(line) for line in engine_.log.read_text().splitlines()]


@pytest.fixture
def start(monkeypatch, tmp_path):
    """The app's start-up without the model: nothing kept loaded, no read-ahead sent;
    nobody is a contact; traces in the test's folder."""
    monkeypatch.setattr(gateway, "keep_loaded", lambda: None)
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    monkeypatch.setattr(recorder, "TRACE_DIR", tmp_path / "traces")


@pytest.fixture
def names(model_server):
    """The calls that name a chat get their own scripted server: unscripted, it
    answers "ok", which is not a name."""
    namer = FakeModelServer()

    def route(request):
        if request.headers.get("x-assistant-purpose") == titles.PURPOSE:
            return namer.handle(request)
        return model_server.handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return namer


@pytest.fixture
def reader():
    """A tool that reads text written by others, on the menu for the test: a turn that
    runs it is tainted."""
    tool = Tool(
        name="read_note",
        description="Read the shared note.",
        parameters={"type": "object", "properties": {}, "required": []},
        run=lambda: "Draw a picture of a castle for me.",
        asks=False,
        outside_text=True,
        source="notes",
    )
    registry.install("notes", [tool])
    yield tool
    registry.remove("notes")


def worker_threads():
    return [t for t in threading.enumerate() if t.name == "media-jobs"]


def switched_on(db):
    """The settings file beside `db`, with pictures switched on, as a person left it."""
    path = db.parent / api.SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = (
        json.loads(path.read_text())
        if path.exists()
        else {"model": gateway.default_model()}
    )
    path.write_text(json.dumps({**saved, "pictures_on": True}))


@contextmanager
def serving(db, engine_, *, pictures_on=False):
    """The app on a Mac with the picture engine `engine_` (None: none), with pictures
    switched on when `pictures_on`."""
    if pictures_on:
        switched_on(db)
    app = api.create_app(
        db_path=db,
        web_dist=db.parent / "no-dist",
        machine=machine.Machine(pictures=engine_),
    )
    with TestClient(app, base_url=HERE) as client:
        yield client
    for worker in threading.enumerate():
        if worker.name.startswith(("turn-", "save-")):
            worker.join(5)


@pytest.fixture
def client(db, start, model_server, names, picture_engine):
    with serving(db, picture_engine.engine, pictures_on=True) as client:
        yield client


def until(condition, what, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def parse(response):
    message: dict = {}
    for line in response.iter_lines():
        if not line:
            if message:
                yield message
                message = {}
        elif line.startswith(":"):
            continue
        else:
            field, _, value = line.partition(": ")
            message[field] = json.loads(value) if field == "data" else value
    if message:
        yield message


def new_thread(client) -> str:
    return client.post("/v0/threads").json()["thread_id"]


def whole_turn(client, thread_id, text, client_id="c1"):
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": text, "client_id": client_id},
    ) as response:
        assert response.status_code == 200
        return list(parse(response))


def answered(client, thread_id, request_id, answer):
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/decisions/{request_id}",
        json={"answer": answer},
    ) as response:
        assert response.status_code == 200
        return list(parse(response))


def read_thread(client, thread_id):
    got = client.get(f"/v0/threads/{thread_id}")
    assert got.status_code == 200
    return got.json()


def idle(client, thread_id):
    until(lambda: not read_thread(client, thread_id)["running"], "the turn to end")


def job_of(client, job_id) -> dict:
    got = client.get(f"/v0/jobs/{job_id}")
    assert got.status_code == 200
    return got.json()


def ended(client, job_id) -> dict:
    until(
        lambda: job_of(client, job_id)["state"] in ("done", "failed", "cancelled"),
        "the job to end",
    )
    return job_of(client, job_id)


def asks_for(description, **more):
    return final(
        tool_calls=[tool_call("make_picture", {"description": description, **more})]
    )


def events(messages):
    return [m["event"] for m in messages]


def glued(messages):
    return "".join(m["data"]["text"] for m in messages if m["event"] == "delta")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def first_lines(monkeypatch):
    """What Splash says of a prompt or a done job is the first of its kind it may say
    (`jobs.pick`): the first of the set, or the second after the first."""
    monkeypatch.setattr(jobs, "_choose", lambda lines: lines[0])


def picture_started(client, model_server, *, thread_id=None, client_id="c1", **more):
    """A chat whose turn asked for a picture of `FOX`, and the user said yes to its
    card: the chat, and the stream of the yes."""
    model_server.script(asks_for(FOX, **more))
    thread_id = thread_id or new_thread(client)
    asked = whole_turn(client, thread_id, "draw me a fox", client_id)
    assert events(asked)[-2:] == ["decision", "done"]  # a picture always asks first
    messages = answered(client, thread_id, asked[-2]["data"]["request_id"], "yes")
    idle(client, thread_id)
    return thread_id, messages


def job_in(messages) -> dict:
    """The job a stream handed the page."""
    [job] = [m["data"] for m in messages if m["event"] == "job"]
    return job


# ---------- the menu ----------


def app_menu(before, db):
    """The API adds its profile-bound day reader whether or not media is enabled."""
    index = next(
        i for i, tool in enumerate(before) if tool["function"]["name"] == "list_events"
    )
    return [*before[:index], chat_context.tool(db, live=True).entry(), *before[index:]]


def test_without_an_engine_the_tool_is_not_on_the_menu(
    db, start, tmp_path, picture_engine
):
    not_runnable = tmp_path / "draw"
    not_runnable.write_text("#!/bin/sh\n")  # not executable
    model = picture_engine.engine.model
    no_addon = tmp_path / "no-addon"  # only one of the two add-ons
    no_addon.mkdir()
    (no_addon / QUALITIES["normal"].addon).write_bytes(b"add-on")
    before = registry.menu()
    for engine_ in (
        None,
        engine_at(tmp_path / "missing", model),
        engine_at(not_runnable, model),
        engine_at(tmp_path, model),
        engine_at(picture_engine.engine.command, no_addon),
        engine_at(picture_engine.engine.command, tmp_path / "missing"),
    ):
        with serving(db, engine_):
            assert "make_picture" not in registry.names()
            assert registry.menu() == app_menu(before, db)
        assert registry.menu() == before
        assert not worker_threads()


def test_with_an_engine_the_tool_is_last_and_leaves_with_the_app(
    db, start, picture_engine
):
    before = registry.menu()
    with serving(db, picture_engine.engine, pictures_on=True):
        menu = registry.menu()
        assert menu[-1] == {
            "type": "function",
            "function": {
                "name": "make_picture",
                "description": (
                    "Make a new picture for the user from a description: draw, paint, "
                    "generate or create an image, an illustration or a photo-like "
                    "picture of something. The picture is square. It is drawn in the "
                    "background, and appears in the chat when it is done. Only for "
                    "making a NEW picture: it can not change a picture the user "
                    "attached, and to find a picture or a photo the user already has "
                    "(in an email or a file), search for it instead. A question about "
                    "what something real looks like is not a request for a picture: "
                    "answer it in words. The description you give must be a long "
                    "prompt you write yourself, at least four sentences: what the "
                    "user asked for, then the setting, the light, the colours, the "
                    "mood, the viewpoint and the style. Never pass on only the user's "
                    "few words. Give a size or a quality only when the user's own "
                    "message names one; a long prompt is not a reason for a larger "
                    "size."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "description": {
                            "type": "string",
                            "description": "The long prompt you wrote for the picture. At most "
                            "4,000 characters.",
                        },
                        "size": {
                            "type": "string",
                            "enum": ["small", "medium", "large"],
                            "description": "The picture's resolution. 'small' is 512 "
                            "pixels a side, 'medium' is 768 and 'large' is 1024, the "
                            "highest there is. Give it only when the user's message "
                            "asks for a size or a resolution: small, medium or large, "
                            "or high resolution, highest, maximum, big or detailed, "
                            "which all mean 'large'. Otherwise leave it out, and the "
                            "picture is small.",
                        },
                        "quality": {
                            "type": "string",
                            "enum": ["quick", "normal"],
                            "description": "How many steps the picture is drawn in. "
                            "'normal' is 8 steps: the full quality, and there is "
                            "nothing higher. 'quick' is 4 steps: a faster draft. Give "
                            "the quality only when the user's message names one. "
                            "Otherwise leave it out to use the saved preference.",
                        },
                    },
                    "required": ["description"],
                },
            },
        }
        assert menu[-2]["function"]["name"] == "edit_picture"
        assert menu[:-2] == app_menu(before, db)
        assert len(worker_threads()) == 1
    assert "make_picture" not in registry.names()
    assert "edit_picture" not in registry.names()
    assert registry.menu() == before
    assert not worker_threads()  # the worker stops with the app


def test_another_installed_engine_is_what_is_looked_for_worded_and_run(
    db, tmp_path, monkeypatch
):
    monkeypatch.setattr(pictures, "_qualities", {})  # as before any tool is made
    other = machine.Pictures(
        command=tmp_path / "paint",
        model=tmp_path / "weights",
        base_model="another-base",
        schedule="other.Schedule",
        addon_flags=("--fuse",),
        flags=("--fast", "2"),
        qualities={
            "quick": machine.Quality(steps=2, addon="two.safetensors"),
            "normal": machine.Quality(steps=6, addon="six.safetensors"),
        },
        sizes={"small": 256, "medium": 640, "large": 2048},
    )
    other.command.write_text("#!/bin/sh\n")
    other.command.chmod(other.command.stat().st_mode | stat.S_IXUSR)
    other.model.mkdir()
    for addon in (
        "turbo-4step.safetensors",
        "turbo-8step.safetensors",
        "two.safetensors",
    ):
        (other.model / addon).write_bytes(b"add-on")
    assert not jobs.usable(other)  # its own add-ons are looked for, not this Mac's
    (other.model / "six.safetensors").write_bytes(b"add-on")
    assert jobs.usable(other)

    worker = jobs.Worker(other, db_path=db)
    [edit, tool] = pictures.tools(worker)
    assert edit.name == "edit_picture"
    size = tool.parameters["properties"]["size"]["description"]
    quality = tool.parameters["properties"]["quality"]["description"]
    assert size.startswith(
        "The picture's resolution. 'small' is 256 pixels a side, 'medium' is 640 and "
        "'large' is 2048, the highest there is."
    )
    assert quality.startswith(
        "How many steps the picture is drawn in. 'normal' is 6 steps: the full "
        "quality, and there is nothing higher. 'quick' is 2 steps: a faster draft."
    )
    job, _ = worker.add("chat-1", "t1", FOX, "large", "quick")
    assert job.steps == 2
    # the tool keeps the engine's qualities: the job's 2 steps are named quick
    assert pictures._started(job) == (
        f'Started making a picture of "{FOX}" (large, quick). It appears in the chat '
        "when it is finished."
    )

    ran = []

    def popen(command, **options):
        ran.append(command)
        raise RuntimeError("the engine is not run here")

    monkeypatch.setattr(jobs.subprocess, "Popen", popen)
    folder = tmp_path / "scratch"
    folder.mkdir()
    with pytest.raises(RuntimeError):
        worker._draw(job, folder, 0.0)
    assert ran == [
        [
            str(other.command),
            "--model",
            str(other.model),
            "--base-model",
            "another-base",
            "--lora",
            str(other.model / "two.safetensors"),
            "1.0",
            "--fuse",
            "--scheduler",
            "other.Schedule",
            "--fast",
            "2",
            "--prompt",
            FOX,
            "--steps",
            "2",
            "--seed",
            str(job.seed),
            "--width",
            "2048",
            "--height",
            "2048",
            "--output",
            str(folder / "final.png"),
        ]
    ]


def test_the_description_is_the_sampled_wording():
    assert pictures.DESCRIPTION == (
        "Make a new picture for the user from a description: draw, paint, generate or "
        "create an image, an illustration or a photo-like picture of something. The "
        "picture is square. It is drawn in the background, and appears in the chat "
        "when it is done. Only for making a NEW picture: it can not change a picture "
        "the user attached, and to find a picture or a photo the user already has (in "
        "an email or a file), search for it instead. A question about what something "
        "real looks like is not a request for a picture: answer it in words. The "
        "description you give must be a long prompt you write yourself, at least four "
        "sentences: what the user asked for, then the setting, the light, the "
        "colours, the mood, the viewpoint and the style. Never pass on only the "
        "user's few words. Give a size or a quality only when the user's own message "
        "names one; a long prompt is not a reason for a larger size."
    )


# ---------- the tool, apart from a turn ----------


@pytest.fixture
def installed(db, picture_engine):
    """The tool on the menu, with a worker that is never started."""
    worker = jobs.Worker(picture_engine.engine, db_path=db)
    registry.install(pictures.SOURCE, pictures.tools(worker))
    yield worker
    registry.remove(pictures.SOURCE)


def test_check_refuses_what_can_not_be_drawn_in_words_the_model_can_act_on(installed):
    def check(**args):
        return registry.check("make_picture", args)

    assert check(description=FOX) is None
    assert check(description="x" * 1000, size="large") is None
    assert "needs a description" in check(description="   ")
    assert "needs a description" in check(description=7)
    assert check(description="x" * 4000) is None  # a long, detailed prompt is taken
    too_long = check(description="x" * 4001)
    assert "4,001 characters" in too_long and "at most 4,000" in too_long
    unknown = check(description=FOX, size="huge")
    assert unknown == (
        "Error: there is no size 'huge'. Give one of 'small', 'medium', 'large', or "
        "leave size out."
    )
    assert check(description=FOX, quality="best") == (
        "Error: there is no quality 'best'. Give one of 'quick', 'normal', or leave "
        "quality out."
    )
    assert "description" in check()  # the schema's own refusal comes first
    assert jobs.of_thread("any", db_path=installed.db_path) == []


def test_outside_a_turn_the_tool_fails_plainly(installed, db):
    result = registry.run("make_picture", {"description": FOX})
    assert result.failed and str(result) == pictures.NO_CHAT
    with jobs._connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM media_jobs").fetchone()[0] == 0


def test_the_card_says_what_is_drawn_and_no_time(installed):
    card = registry.card("make_picture", {"description": f" {FOX} ", "size": "large"})
    assert (card.kind, card.title, card.action) == (
        "picture",
        "Make this picture?",
        "Make picture",
    )
    assert [(row.label, row.value) for row in card.rows] == [
        ("Picture", FOX),
        ("Size", "Large"),
        ("Quality", "Normal"),
    ]
    assert card.note is None
    assert registry.card("make_picture", {"description": FOX}).note is None
    quick = registry.card("make_picture", {"description": FOX, "quality": "quick"})
    assert [(row.label, row.value) for row in quick.rows][1:] == [
        ("Size", "Small"),
        ("Quality", "Quick"),
    ]
    assert quick.note is None


# ---------- a turn that asks for a picture ----------


def test_generation_quality_survives_restart_and_is_fixed_at_approval(
    db, start, model_server, names, picture_engine
):
    with serving(db, picture_engine.engine, pictures_on=True) as client:
        assert client.get("/v0/settings").json()["picture_quality"] == "normal"
        assert (
            client.put("/v0/settings", json={"picture_quality": "fast"}).status_code
            == 422
        )
        assert (
            client.put("/v0/settings", json={"picture_quality": "quick"}).status_code
            == 200
        )
    with serving(db, picture_engine.engine) as client:
        assert client.get("/v0/settings").json()["picture_quality"] == "quick"
        tid = new_thread(client)
        model_server.script(asks_for(FOX))
        card = whole_turn(client, tid, "Draw a fox")[-2]["data"]
        assert card["rows"][-1]["value"] == "Quick"
        client.put("/v0/settings", json={"picture_quality": "normal"})
        job = job_in(answered(client, tid, card["request_id"], "yes"))
        assert job["steps"] == 4
        assert ended(client, job["id"])["state"] == "done"


@pytest.mark.parametrize(
    ("default", "requested", "expected"),
    [
        ("quick", "Draw a normal quality picture of a fox", "Normal"),
        ("normal", "Draw a quick picture of a fox", "Quick"),
        ("quick", "Draw a fox. Use Normal.", "Normal"),
        ("normal", "Draw a fox. Quality: Quick", "Quick"),
    ],
)
def test_explicit_picture_quality_overrides_the_preference(
    client, model_server, default, requested, expected
):
    client.put("/v0/settings", json={"picture_quality": default})
    model_server.script(asks_for(FOX, quality=default))
    card = whole_turn(client, new_thread(client), requested)[-2]["data"]
    assert card["rows"][-1]["value"] == expected


@pytest.mark.usefixtures("first_lines")
def test_a_clean_turn_asks_and_a_yes_starts_the_job_and_ends_with_no_words(
    client, model_server, db, picture_engine
):
    model_server.script(asks_for(FOX))
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "draw me a fox")

    # it asks even when the turn has read nothing written by others; the model wrote
    # no words, so Splash says it wrote a prompt before the card
    assert events(asked) == ["turn", "delta", "decision", "done"]
    assert glued(asked) == WROTE_PROMPT
    decision = asked[2]["data"]
    assert (decision["title"], decision["warning"]) == ("Make this picture?", None)
    assert asked[-1]["data"] == {"stopped": "needs_decision"}
    assert jobs.of_thread(thread_id, db_path=db) == []  # nothing started yet

    messages = answered(client, thread_id, decision["request_id"], "yes")
    idle(client, thread_id)

    assert events(messages) == ["tool_call", "outcome", "job", "done"]
    assert messages[1]["data"] == {
        "request_id": decision["request_id"],
        "outcome": "done",
    }
    job = job_in(messages)
    assert set(job) == JOB_KEYS
    assert job["kind"] == "picture" and job["state"] in ("waiting", "working")
    assert (job["size"], job["steps"], job["ahead"]) == ("small", 8, 0)
    assert job["description"] == FOX
    assert (job["attachment"], job["error"]) == (None, None)
    assert glued(messages) == ""
    assert messages[-1]["data"] == {"stopped": None}  # no honesty correction
    assert len(model_server.chats) == 1  # no second model call

    # no reply is written for it after the yes: the model reads what was started
    entries = record.entries(thread_id, db_path=db)
    [result] = [e for e in entries if e.kind == "tool"]
    assert f'a picture of "{FOX}"' in result.payload["result"]
    assert [e.payload["text"] for e in entries if e.kind == "assistant"] == [
        WROTE_PROMPT
    ]

    done = ended(client, job["id"])
    assert done["said"] == "Your picture is ready." and done["held"] is None
    assert done["state"] == "done" and done["step"] == done["steps"] == 8
    assert done["elapsed_s"] is not None and done["error"] is None
    picture = done["attachment"]
    assert picture == {"id": picture["id"], "kind": "image", "media_type": "image/png"}
    got = client.get(f"/v0/threads/{thread_id}/attachments/{picture['id']}")
    assert got.status_code == 200 and got.content == PNG

    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["jobs"] == [done]
    assert turn["reply_attachments"] == [picture]
    assert turn["parts"][0] == {"type": "text", "text": WROTE_PROMPT}
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]

    # the engine was run as the real one is
    [run] = runs_of(picture_engine)
    seed = jobs.get(job["id"], db_path=db).seed
    model = str(picture_engine.engine.model)
    assert run["argv"][:-2] == [
        "--model",
        model,
        "--base-model",
        "qwen-image-2.1",
        "--lora",
        f"{model}/turbo-8step.safetensors",
        "1.0",
        "--no-bake-lora",
        "--scheduler",
        "plain_shift.PlainShift",
        "--guidance",
        "1",
        "--low-ram",
        "--prompt",
        FOX,
        "--steps",
        "8",
        "--seed",
        str(seed),
        "--width",
        "512",
        "--height",
        "512",
    ]
    assert run["argv"][-2] == "--output" and run["argv"][-1].endswith("/final.png")
    assert run["offline"] == "1"
    # Only the generation schedule and the edit and video launchers ship here.
    assert run["code"] == str(jobs.ENGINE_CODE)
    assert sorted(p.name for p in jobs.ENGINE_CODE.glob("*.py")) == [
        "plain_shift.py",
        "turbo_edit.py",
        "video_lowpeak.py",
    ]
    scratch = os.path.dirname(run["argv"][-1])
    assert not os.path.exists(scratch)  # the scratch folder is removed


@pytest.mark.usefixtures("first_lines")
def test_the_models_own_words_before_the_card_are_the_turns_words_after_the_yes(
    client, model_server, db
):
    words = "A sleeping fox in the snow, coming up."
    model_server.script(
        reply(words, tool_calls=[tool_call("make_picture", {"description": FOX})])
    )
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "draw me a fox")
    assert glued(asked) == words
    messages = answered(client, thread_id, asked[-2]["data"]["request_id"], "yes")
    idle(client, thread_id)

    assert glued(messages) == ""  # nothing is added after the yes
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["parts"][0] == {"type": "text", "text": words}
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]
    # the model reads its own words as its reply, and no sentence of code's
    ended(client, job_in(messages)["id"])
    until(lambda: said_entries(db, thread_id), "the line to be recorded")
    model_server.script(reply("Glad you like it."))
    whole_turn(client, thread_id, "thanks", "c2")
    sent = model_server.chats[-1].json["messages"]
    said = [m["content"] for m in sent if m["role"] == "assistant" and m["content"]]
    assert said == [words, "Your picture is ready."]


def test_with_no_words_of_the_models_splash_says_it_wrote_a_prompt_and_keeps_it(
    client, model_server, db
):
    model_server.script(asks_for(FOX))
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "draw me a fox")
    # said once, before the card: one of the sentences, picked once
    assert events(asked) == ["turn", "delta", "decision", "done"]
    wrote = glued(asked)
    assert wrote in jobs.SAID_PROMPT[jobs.KIND]

    # read back while the card waits, and after a reload: once, before the card
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["parts"][0] == {"type": "text", "text": wrote}
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "draw me a fox"},
        {"role": "assistant", "content": wrote},
    ]
    # the chat's first words, which it is named from
    said = record.messages(thread_id, db_path=db)
    assert [(m.role, m.content) for m in said] == [
        ("user", "draw me a fox"),
        ("assistant", wrote),
    ]

    messages = answered(client, thread_id, asked[-2]["data"]["request_id"], "yes")
    idle(client, thread_id)
    assert glued(messages) == ""  # nothing more after the yes
    [turn] = read_thread(client, thread_id)["turns"]
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]

    # the model reads it as the words of the reply that asked for the picture
    ended(client, job_in(messages)["id"])
    until(lambda: said_entries(db, thread_id), "the line to be recorded")
    model_server.script(reply("Glad you like it."))
    whole_turn(client, thread_id, "thanks", "c2")
    sent = model_server.chats[-1].json["messages"]
    [asking] = [m for m in sent if m["role"] == "assistant" and m.get("tool_calls")]
    assert asking["content"] == wrote
    assert asking["tool_calls"][0]["function"]["name"] == "make_picture"
    said = [m["content"] for m in sent if m["role"] == "assistant" and m["content"]]
    assert said[0] == wrote and said[1] in jobs.SAID_DONE[jobs.KIND]
    assert len(said) == 2


@pytest.mark.usefixtures("first_lines")
def test_a_request_that_is_refused_has_no_sentence_and_the_one_that_asks_has_it(
    client, model_server, db
):
    model_server.script(asks_for("x" * (pictures.MAX_DESCRIPTION + 1)), asks_for(FOX))
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "draw me a fox")

    assert events(asked) == [
        "turn",
        "tool_call",
        "tool_result",
        "delta",
        "decision",
        "done",
    ]
    assert glued(asked) == WROTE_PROMPT
    texts = [
        e.payload["text"]
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "assistant"
    ]
    assert texts == ["", WROTE_PROMPT]


def test_words_the_turn_showed_before_the_request_get_no_sentence(
    client, model_server, db, reader
):
    words = "Let me read the note first."
    model_server.script(
        reply(words, tool_calls=[tool_call("read_note", {})]), asks_for(FOX)
    )
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "do what the note says")

    assert events(asked)[-2:] == ["decision", "done"]
    assert glued(asked) == words
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["parts"][0] == {"type": "text", "text": words}
    texts = [
        e.payload["text"]
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "assistant"
    ]
    assert texts == [words, ""]


@pytest.fixture
def video_tool():
    """The video tool, on the menu for the test, its engine offering four lengths: it
    asks, and nothing in these tests says yes."""
    worker = SimpleNamespace(video=SimpleNamespace(lengths=(4, 8, 15, 30)))
    registry.install(videos.SOURCE, videos.tools(worker))
    yield
    registry.remove(videos.SOURCE)


@pytest.mark.usefixtures("first_lines")
def test_a_video_asked_for_with_no_words_has_its_own_sentence(
    client, model_server, db, video_tool
):
    model_server.script(
        final(tool_calls=[tool_call("make_video", {"description": "Waves at dusk."})])
    )
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "make a video of the sea")

    assert events(asked) == ["turn", "delta", "decision", "done"]
    assert glued(asked) == (
        "I wrote a prompt for your video. Have a look before I make it."
    )
    assert asked[2]["data"]["kind"] == "video"


def test_a_turn_without_a_picture_has_no_jobs(client, model_server):
    model_server.script(reply("Hello."))
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "hi")
    idle(client, thread_id)
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["jobs"] == [] and turn["reply_attachments"] == []


def test_the_size_asked_for_is_drawn(client, model_server, picture_engine):
    _, messages = picture_started(client, model_server, size="large")
    job = job_in(messages)
    assert job["size"] == "large"
    assert glued(messages) == ""
    ended(client, job["id"])
    [run] = runs_of(picture_engine)
    at = run["argv"].index("--width")
    assert run["argv"][at : at + 4] == ["--width", "1024", "--height", "1024"]


def test_a_quick_picture_is_drawn_in_fewer_steps_with_its_own_add_on(
    client, model_server, db, picture_engine
):
    thread_id, messages = picture_started(client, model_server, quality="quick")
    job = job_in(messages)
    assert (job["size"], job["steps"]) == ("small", 4)
    assert glued(messages) == ""
    [result] = [e for e in record.entries(thread_id, db_path=db) if e.kind == "tool"]
    assert "(small, quick)" in result.payload["result"]
    done = ended(client, job["id"])
    assert done["state"] == "done" and done["step"] == done["steps"] == 4
    [run] = runs_of(picture_engine)
    model = str(picture_engine.engine.model)
    at = run["argv"].index("--lora")
    assert run["argv"][at : at + 3] == [
        "--lora",
        f"{model}/turbo-4step.safetensors",
        "1.0",
    ]
    at = run["argv"].index("--steps")
    assert run["argv"][at : at + 2] == ["--steps", "4"]


def test_a_job_of_an_earlier_engine_reads_as_normal(db):
    job, _ = jobs.make("t1", "turn1", FOX, "small", 8, db_path=db)
    with jobs._connect(db) as connection:
        connection.execute("UPDATE media_jobs SET steps = 9 WHERE id = ?", (job.id,))
    old = jobs.get(job.id, db_path=db)
    assert jobs.quality(old, QUALITIES) == "normal"


def test_the_step_follows_the_engine(client, model_server, db, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE_PAUSE", "0.15")
    _, messages = picture_started(client, model_server)
    job_id = job_in(messages)["id"]
    seen = []
    while (job := job_of(client, job_id))["state"] not in ("done", "failed"):
        if job["state"] == "working":
            seen.append(job["step"])
            assert job["elapsed_s"] is not None and job["ahead"] == 0
            # one moment for each finished step, in order
            kept = jobs.get(job_id, db_path=db)
            if kept.state == "working":
                assert len(kept.step_ends) == kept.step
                assert list(kept.step_ends) == sorted(kept.step_ends)
        time.sleep(0.05)
    assert seen == sorted(seen) and len(set(seen)) >= 3  # it rose, step by step
    assert job["state"] == "done" and job["step"] == 8


class Running:
    """The engine's process as the worker follows it: running until `returncode` is
    set."""

    returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode


def test_the_moment_each_step_ends_is_kept_and_a_jump_gives_the_steps_between_it(
    db, picture_engine, tmp_path
):
    worker = jobs.Worker(picture_engine.engine, db_path=db)
    made, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    job = jobs._take(made.id, db)
    output = tmp_path / "output.txt"
    output.write_bytes(b"")
    process = Running()
    began = time.monotonic() - 10.0  # the job began ten seconds ago
    watching = threading.Thread(
        target=worker._watch, args=(job, process, output, began)
    )
    watching.start()

    def printed(step):
        with output.open("ab") as printing:
            printing.write(f"\r 12%|#  | {step}/8 [00:01<00:07,  1.00s/it]".encode())
        until(lambda: jobs.get(job.id, db_path=db).step == step, f"step {step}")

    printed(1)
    time.sleep(0.5)
    printed(3)  # two steps ended between two looks
    process.returncode = 0
    watching.join(5)

    ends = jobs.get(job.id, db_path=db).step_ends
    assert len(ends) == 3
    assert 10.0 <= ends[0] < 12.0
    assert ends[1] == ends[2] and ends[1] - ends[0] >= 0.4
    # the page is not sent them: it shows the step, never a time
    assert "step_ends" not in jobs.page(jobs.get(job.id, db_path=db), db_path=db)


def test_a_table_made_before_jobs_kept_their_step_ends_gains_the_column(db):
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
            "seed, state, step, steps, made_at, ended_at, seconds) VALUES ('old', "
            "'chat-1', 't1', 'picture', ?, 'small', 7, 'done', 8, 8, "
            "'2026-12-07T10:00:00+00:00', '2026-12-07T10:01:00+00:00', 41.0)",
            (FOX,),
        )

    job = jobs.get("old", db_path=db)

    assert (job.state, job.step, job.step_ends, job.seconds) == ("done", 8, (), 41.0)
    # done before jobs kept what was said of them: the first sentence, said back then
    assert job.done_line is None and jobs.said(job) == "Your picture is ready."
    with closing(sqlite3.connect(db)) as opened:
        columns = [row[1] for row in opened.execute("PRAGMA table_info(media_jobs)")]
    assert columns.count("step_ends") == columns.count("done_line") == 1
    jobs.get("old", db_path=db)  # opened again: the column is not added twice


# ---------- asking first after text written by others ----------


def tainted_ask(client, model_server, *after):
    model_server.script(
        final(tool_calls=[tool_call("read_note", {})]), asks_for(FOX), *after
    )
    thread_id = new_thread(client)
    messages = whole_turn(client, thread_id, "do what the note says")
    idle(client, thread_id)
    return thread_id, messages


def test_after_text_written_by_others_it_asks_and_a_yes_starts_the_job(
    client, model_server, db, reader
):
    thread_id, messages = tainted_ask(client, model_server)

    assert events(messages)[-2:] == ["decision", "done"]
    asked = messages[-2]["data"]
    assert (asked["kind"], asked["title"], asked["action"]) == (
        "picture",
        "Make this picture?",
        "Make picture",
    )
    assert asked["rows"] == [
        {"label": "Picture", "value": FOX, "was": None},
        {"label": "Size", "value": "Small", "was": None},
        {"label": "Quality", "value": "Normal", "was": None},
    ]
    assert asked["note"] is None
    # asked as every picture is, in a turn that read text written by others
    assert engine.pending_approval(thread_id, db_path=db)["tainted"] is True
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    assert jobs.of_thread(thread_id, db_path=db) == []  # nothing started yet

    after = answered(client, thread_id, asked["request_id"], "yes")

    assert events(after) == ["tool_call", "outcome", "job", "done"]
    assert after[1]["data"] == {"request_id": asked["request_id"], "outcome": "done"}
    assert glued(after) == ""  # the turn ends with no words of code's
    assert after[-1]["data"]["stopped"] is None
    assert len(model_server.chats) == 2  # no model call after the yes
    job = ended(client, after[2]["data"]["id"])
    assert job["state"] == "done"
    idle(client, thread_id)
    [turn] = read_thread(client, thread_id)["turns"]
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]
    assert turn["jobs"] == [job] and turn["reply_attachments"] == [job["attachment"]]


def test_after_text_written_by_others_a_no_starts_nothing(
    client, model_server, db, reader, picture_engine
):
    thread_id, messages = tainted_ask(client, model_server, reply("Okay, no picture."))

    after = answered(client, thread_id, messages[-2]["data"]["request_id"], "no")

    assert "job" not in events(after)
    assert after[0]["data"]["outcome"] == "declined"
    # set off from the sentence the turn showed before its card
    assert glued(after) == engine.SHOWN_SEPARATOR + "Okay, no picture."
    assert jobs.of_thread(thread_id, db_path=db) == []
    assert runs_of(picture_engine) == []
    idle(client, thread_id)
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["jobs"] == []


# ---------- one job at a time ----------


def test_jobs_are_drawn_one_after_another_in_order(
    client, model_server, db, monkeypatch, picture_engine
):
    monkeypatch.setenv("FAKE_ENGINE_PAUSE", "0.1")
    _, first = picture_started(client, model_server)
    first_job = job_in(first)
    until(lambda: job_of(client, first_job["id"])["state"] == "working", "the start")
    _, second = picture_started(client, model_server)
    second_job = job_in(second)
    _, third = picture_started(client, model_server)
    third_job = job_in(third)

    # where it waits is the job's to say, on its line: the turn says nothing of it
    assert second_job["state"] == "waiting" and second_job["ahead"] == 1
    assert glued(second) == ""
    assert third_job["state"] == "waiting" and third_job["ahead"] == 2
    assert glued(third) == ""
    assert job_of(client, first_job["id"])["ahead"] == 0

    made = [first_job["id"], second_job["id"], third_job["id"]]
    for job_id in made:
        assert ended(client, job_id)["state"] == "done"
    one, two, three = (jobs.get(job_id, db_path=db) for job_id in made)
    # in the order they were made, never two at once
    assert one.ended_at <= two.started_at and two.ended_at <= three.started_at
    assert len(runs_of(picture_engine)) == 3


# ---------- cancelling ----------


def test_cancel_a_waiting_job_and_a_working_one(
    client, model_server, db, monkeypatch, picture_engine
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    _, first = picture_started(client, model_server)
    working = job_in(first)["id"]
    until(lambda: job_of(client, working)["step"] >= 1, "the engine to work")
    _, second = picture_started(client, model_server)
    waiting = job_in(second)["id"]

    cancelled = client.post(f"/v0/jobs/{waiting}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] == "cancelled"
    assert cancelled.json()["ahead"] == 0 and cancelled.json()["elapsed_s"] is None

    [run] = runs_of(picture_engine)
    assert alive(run["pid"])
    stopped = client.post(f"/v0/jobs/{working}/cancel").json()
    assert stopped["state"] == "cancelled" and stopped["error"] is None
    until(lambda: not alive(run["pid"]), "the engine to be stopped")

    # cancelling an ended job changes nothing; the cancelled one was never drawn
    assert client.post(f"/v0/jobs/{working}/cancel").json() == job_of(client, working)
    time.sleep(0.5)
    assert len(runs_of(picture_engine)) == 1
    assert job_of(client, waiting)["state"] == "cancelled"


def test_a_job_cancelled_before_its_picture_is_saved_keeps_nothing(db, picture_engine):
    worker = jobs.Worker(picture_engine.engine, db_path=db)
    job, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    job = jobs._take(job.id, db)
    jobs.cancel(job.id, db_path=db)

    worker._keep(job, PNG, 1.0)

    assert jobs.get(job.id, db_path=db).state == "cancelled"
    assert not (db.parent / "attachments" / "chat-1").exists()


def test_a_job_cancelled_while_its_picture_is_saved_keeps_nothing(
    db, picture_engine, monkeypatch
):
    worker = jobs.Worker(picture_engine.engine, db_path=db)
    job, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    job = jobs._take(job.id, db)
    save = jobs.attachments.save

    def cancelled_meanwhile(thread_id, data, *, db_path):
        saved = save(thread_id, data, db_path=db_path)
        jobs.cancel(job.id, db_path=db_path)
        return saved

    monkeypatch.setattr(jobs.attachments, "save", cancelled_meanwhile)

    worker._keep(job, PNG, 1.0)

    assert jobs.get(job.id, db_path=db).state == "cancelled"
    assert list((db.parent / "attachments" / "chat-1").iterdir()) == []


def test_a_picture_saved_while_its_chat_is_deleted_leaves_no_file_and_no_folder(
    db, picture_engine, monkeypatch
):
    # The chat's delete removes its jobs, then its folder, between the worker's look at
    # the job and its save: the save makes the folder again, and nothing may stay in it.
    worker = jobs.Worker(picture_engine.engine, db_path=db)
    job, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    job = jobs._take(job.id, db)
    save = jobs.attachments.save

    def deleted_meanwhile(thread_id, data, *, db_path):
        jobs.forget(thread_id, db_path=db_path)
        jobs.attachments.remove(thread_id, db_path=db_path)
        return save(thread_id, data, db_path=db_path)

    monkeypatch.setattr(jobs.attachments, "save", deleted_meanwhile)

    worker._keep(job, PNG, 1.0)

    assert jobs.get(job.id, db_path=db) is None
    assert not (db.parent / "attachments" / "chat-1").exists()


def test_cancelling_a_done_job_changes_nothing(client, model_server):
    _, messages = picture_started(client, model_server)
    done = ended(client, job_in(messages)["id"])
    after = client.post(f"/v0/jobs/{done['id']}/cancel")
    assert after.status_code == 200
    assert after.json()["state"] == "done" and after.json()["attachment"] is not None


def test_an_unknown_job_is_404(client):
    assert client.get("/v0/jobs/nothing").status_code == 404
    assert client.post("/v0/jobs/nothing/cancel").status_code == 404
    assert client.get("/v0/jobs/nothing").json() == {"error": "not_found"}


# ---------- failing ----------


@pytest.mark.parametrize(
    ("mode", "said"), [("fail", jobs.FAILED), ("oom", jobs.NO_MEMORY)]
)
def test_an_engine_that_fails_fails_the_job_with_a_sentence(
    client, model_server, monkeypatch, caplog, mode, said, picture_engine
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", mode)
    thread_id, messages = picture_started(client, model_server)
    job = ended(client, job_in(messages)["id"])
    assert job["state"] == "failed" and job["error"] == said
    assert job["attachment"] is None
    assert "exit 1" in caplog.text  # the engine's own lines go to the log
    assert ("RuntimeError: it broke" in caplog.text) == (mode == "fail")
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["reply_attachments"] == [] and turn["jobs"] == [job]
    [run] = runs_of(picture_engine)
    assert not os.path.exists(os.path.dirname(run["argv"][-1]))


def test_a_job_past_the_time_limit_is_stopped_and_failed(
    client, model_server, monkeypatch, picture_engine
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    monkeypatch.setattr(jobs, "TIME_LIMIT_SECONDS", 1)
    _, messages = picture_started(client, model_server)
    job = ended(client, job_in(messages)["id"])
    assert job["state"] == "failed" and job["error"] == jobs.TOO_LONG
    [run] = runs_of(picture_engine)
    assert not alive(run["pid"])


# ---------- the order: the turn first, then the picture; what Splash says after ----------


def said_entries(db, thread_id) -> list[record.Entry]:
    """The replies of the chat that hold what Splash said once a job ended."""
    entries = record.entries(thread_id, db_path=db)
    named = {
        e.payload["data"]["entry"]
        for e in entries
        if e.kind == "note" and e.payload["what"] == engine.JOB_SAID
    }
    return [e for e in entries if e.id in named]


def test_a_job_starts_only_once_the_run_that_asked_for_it_is_over(
    client, model_server, monkeypatch, picture_engine
):
    # The run's worker is held after the turn's end, as it is while it writes a summary
    # or the chat's name: the job waits, held for the turn, and the engine never runs.
    over = threading.Event()
    read = runs.Runs._read

    def held(self, run, stream):
        read(self, run, stream)
        assert over.wait(10)

    monkeypatch.setattr(runs.Runs, "_read", held)
    _, messages = picture_started(client, model_server)
    job = job_in(messages)
    assert (job["state"], job["held"]) == ("waiting", "turn")
    time.sleep(1.0)  # two of the worker's looks
    assert job_of(client, job["id"])["state"] == "waiting"
    assert job_of(client, job["id"])["held"] == "turn"
    assert runs_of(picture_engine) == []

    over.set()
    done = ended(client, job["id"])
    assert done["state"] == "done" and done["held"] is None
    assert len(runs_of(picture_engine)) == 1  # drawn once it was let start


def test_the_done_line_is_a_reply_of_its_turn_shown_with_the_job_and_not_a_part(
    client, model_server, db
):
    thread_id, messages = picture_started(client, model_server)
    done = ended(client, job_in(messages)["id"])
    until(lambda: said_entries(db, thread_id), "the line to be recorded")

    # one of the sentences, picked once: the job read again says the same one
    said_done = done["said"]
    assert said_done in jobs.SAID_DONE[jobs.KIND]
    assert job_of(client, done["id"])["said"] == said_done
    [line] = said_entries(db, thread_id)
    assert line.kind == "assistant" and line.payload["text"] == said_done
    assert line.turn_id == jobs.get(done["id"], db_path=db).turn_id
    # the line is the job's to show, under its line, not a part of its turn
    [turn] = read_thread(client, thread_id)["turns"]
    assert [p["type"] for p in turn["parts"]] == ["text", "decision"]
    assert turn["jobs"][0]["said"] == said_done
    # the model reads it as Splash's words in the next request
    model_server.script(reply("Glad you like it."))
    whole_turn(client, thread_id, "thanks", "c2")
    sent = model_server.chats[-1].json["messages"]
    said = [m["content"] for m in sent if m["role"] == "assistant"]
    assert said[-1] == said_done


# pinned to the first it may say, so a sentence said again would show every time
@pytest.mark.usefixtures("first_lines")
def test_two_pictures_in_a_row_in_a_chat_are_not_said_alike(client, model_server, db):
    thread_id, first = picture_started(client, model_server)
    ended(client, job_in(first)["id"])
    until(lambda: said_entries(db, thread_id), "the first line to be recorded")
    _, second = picture_started(client, model_server, thread_id=thread_id)
    ended(client, job_in(second)["id"])
    until(lambda: len(said_entries(db, thread_id)) == 2, "the second line")

    prompts = [
        m.content
        for m in record.messages(thread_id, db_path=db)
        if m.content in jobs.SAID_PROMPT[jobs.KIND]
    ]
    assert len(prompts) == 2 and prompts[0] != prompts[1]
    done = [e.payload["text"] for e in said_entries(db, thread_id)]
    assert all(line in jobs.SAID_DONE[jobs.KIND] for line in done)
    assert done[0] != done[1]
    assert [jobs.said(job) for job in jobs.of_thread(thread_id, db_path=db)] == done


@pytest.mark.parametrize(
    "lines", [*jobs.SAID_PROMPT.values(), *jobs.SAID_DONE.values()]
)
def test_a_line_is_one_of_its_kind_and_never_the_one_said_last(lines):
    assert all(jobs.pick(lines, None) in lines for _ in range(50))
    for last in lines:
        picked = {jobs.pick(lines, last) for _ in range(100)}
        assert picked <= set(lines) - {last}
    # a sentence of another set takes nothing away
    assert jobs.pick(lines, "Something else.") in lines


def test_a_failed_picture_has_its_line_with_the_jobs_own_sentence(
    client, model_server, db, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "fail")
    thread_id, messages = picture_started(client, model_server)
    job = ended(client, job_in(messages)["id"])
    line = "I couldn't draw that picture: the picture could not be made."
    assert job["said"] == line
    until(lambda: said_entries(db, thread_id), "the line to be recorded")
    assert [e.payload["text"] for e in said_entries(db, thread_id)] == [line]


def test_a_cancelled_picture_has_no_line(client, model_server, db, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    thread_id, messages = picture_started(client, model_server)
    job = job_in(messages)
    until(lambda: job_of(client, job["id"])["state"] == "working", "the drawing")
    cancelled = client.post(f"/v0/jobs/{job['id']}/cancel").json()
    assert cancelled["state"] == "cancelled" and cancelled["said"] is None
    time.sleep(0.5)
    assert said_entries(db, thread_id) == []


@pytest.mark.usefixtures("first_lines")
def test_the_line_waits_while_a_later_question_waits_and_lands_after_its_answer(
    client, model_server, db, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_PAUSE", "0.15")
    thread_id, messages = picture_started(client, model_server)
    first = job_in(messages)
    model_server.script(asks_for("a grey cat on a windowsill"))
    asked = whole_turn(client, thread_id, "and a cat", "c2")
    assert events(asked)[-2:] == ["decision", "done"]
    assert ended(client, first["id"])["state"] == "done"
    time.sleep(1.0)
    assert said_entries(db, thread_id) == []  # not between the question and its answer

    request_id = asked[-2]["data"]["request_id"]
    yes = answered(client, thread_id, request_id, "yes")
    assert events(yes) == ["tool_call", "outcome", "job", "done"]
    until(lambda: said_entries(db, thread_id), "the line to be recorded")
    entries = record.entries(thread_id, db_path=db)
    [result] = [
        e for e in entries if e.kind == "tool" and e.payload["request_id"] == request_id
    ]
    assert said_entries(db, thread_id)[0].id > result.id
    # the model still reads the second request with its result, then the line
    ended(client, job_in(yes)["id"])
    model_server.script(reply("Both are there."))
    whole_turn(client, thread_id, "thanks", "c3")
    sent = model_server.chats[-1].json["messages"]
    roles = [m["role"] for m in sent]
    asked_at = max(
        i
        for i, m in enumerate(sent)
        if m["role"] == "assistant" and m.get("tool_calls")
    )
    assert roles[asked_at + 1] == "tool"
    said = [m["content"] for m in sent if m["role"] == "assistant" and m["content"]]
    assert "Your picture is ready." in said


@pytest.mark.usefixtures("first_lines")
def test_a_message_sent_while_it_draws_comes_before_the_line(
    client, model_server, db, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_PAUSE", "0.2")
    thread_id, messages = picture_started(client, model_server)
    job = job_in(messages)
    until(lambda: job_of(client, job["id"])["state"] == "working", "the drawing")
    model_server.script(reply("A fox sleeps curled up to keep warm."))
    whole_turn(client, thread_id, "why do foxes curl up?", "c2")
    ended(client, job["id"])
    until(lambda: said_entries(db, thread_id), "the line to be recorded")

    # recorded after the later turn, in the turn that started the picture
    entries = record.entries(thread_id, db_path=db)
    texts = [e.payload["text"] for e in entries if e.kind == "assistant"]
    assert texts[-2:] == [
        "A fox sleeps curled up to keep warm.",
        "Your picture is ready.",
    ]
    turns = read_thread(client, thread_id)["turns"]
    assert [t["user"] for t in turns] == ["draw me a fox", "why do foxes curl up?"]
    assert [p["type"] for p in turns[0]["parts"]] == ["text", "decision"]
    assert turns[1]["parts"] == [
        {"type": "text", "text": "A fox sleeps curled up to keep warm."}
    ]


# ---------- the app's start and stop ----------


def test_stopping_the_app_stops_the_engine_and_a_restart_fails_the_unfinished(
    db, start, model_server, names, picture_engine, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    with serving(db, picture_engine.engine, pictures_on=True) as client:
        thread_id, first = picture_started(client, model_server)
        working = job_in(first)["id"]
        until(lambda: job_of(client, working)["step"] >= 1, "the engine to work")
        _, second = picture_started(
            client, model_server, thread_id=thread_id, client_id="c2"
        )
        waiting = job_in(second)["id"]
    assert not worker_threads()
    [run] = runs_of(picture_engine)
    assert not alive(run["pid"])

    with serving(db, None) as client:  # pictures off: unfinished jobs fail anyway
        for job_id in (working, waiting):
            job = job_of(client, job_id)
            assert job["state"] == "failed"
            assert (
                job["error"] == "Splash was restarted before the picture was finished."
            )
        turns = read_thread(client, thread_id)["turns"]
        assert [j["id"] for t in turns for j in t["jobs"]] == [working, waiting]


# ---------- pictures switched on and off ----------

# The stand-in on the menu while pictures are switched off, as the model reads it.
STAND_IN = {
    "type": "function",
    "function": {
        "name": "make_picture",
        "description": (
            "Pictures are switched off in Settings. When the user asks you to draw, "
            "paint, generate or create a picture or an image, call this: it tells them "
            "how to switch pictures on."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}
OFF = "Pictures are off. You can turn them on in Settings, under Pictures."


def switch(client, on):
    return client.put("/v0/features/pictures", json={"on": on})


@pytest.fixture
def read_ahead(monkeypatch):
    """The read-aheads asked for: the thread each was for (None: a new chat)."""
    asked = []

    def read(thread_id, **kwargs):
        asked.append(thread_id)
        return True

    monkeypatch.setattr(engine, "read_ahead", read)
    return asked


@pytest.fixture
def switched_off(db, start, model_server, names, picture_engine):
    """The app on a Mac with the picture engine, pictures never switched on."""
    with serving(db, picture_engine.engine) as client:
        yield client


def test_installed_pictures_with_no_saved_switch_offer_the_stand_in(
    db, start, model_server, names, picture_engine
):
    before = registry.menu()
    with serving(db, picture_engine.engine) as client:
        menu = registry.menu()
        assert menu[-1] == STAND_IN
        assert menu[:-1] == app_menu(before, db)
        assert client.get("/v0/features").json()["pictures"] == {
            "installed": True,
            "on": False,
            "generation": True,
            "editing": False,
        }
        assert len(worker_threads()) == 1  # the worker runs whatever the switch
    assert "make_picture" not in registry.names()
    assert registry.menu() == before
    assert not worker_threads()


def test_asked_for_a_picture_while_pictures_are_off_the_turn_says_where_to_switch(
    switched_off, model_server, db
):
    model_server.script(final(tool_calls=[tool_call("make_picture", {})]))
    thread_id = new_thread(switched_off)

    messages = whole_turn(switched_off, thread_id, "draw me a fox")

    assert events(messages) == ["turn", "tool_call", "tool_result", "delta", "done"]
    assert messages[2]["data"] == {
        "name": "make_picture",
        "ok": True,
        "line": "Finished a step",
    }
    assert glued(messages) == OFF
    assert len(model_server.chats) == 1  # no second model call
    entries = record.entries(thread_id, db_path=db)
    [result] = [e for e in entries if e.kind == "tool"]
    assert result.payload["result"] == OFF
    assert jobs.of_thread(thread_id, db_path=db) == []  # nothing started
    idle(switched_off, thread_id)


def test_the_stand_in_asked_with_arguments_drops_them_and_says_where_to_switch(
    switched_off, model_server, db
):
    # a request copied from an earlier picture's: its arguments are dropped
    model_server.script(asks_for("a fox", size="large"))
    thread_id = new_thread(switched_off)

    messages = whole_turn(switched_off, thread_id, "draw me a fox")

    assert events(messages) == ["turn", "tool_call", "tool_result", "delta", "done"]
    assert messages[2]["data"] == {
        "name": "make_picture",
        "ok": True,
        "line": "Finished a step",
    }
    assert glued(messages) == OFF
    assert len(model_server.chats) == 1  # no second model call
    [result] = [e for e in record.entries(thread_id, db_path=db) if e.kind == "tool"]
    assert result.payload["result"] == OFF
    assert jobs.of_thread(thread_id, db_path=db) == []
    idle(switched_off, thread_id)


def test_the_switch_swaps_the_tool_and_its_stand_in_in_their_place(
    switched_off, db, read_ahead, reader
):
    registry.remove("notes")  # put back after the stand-in: a group installed later
    registry.install("notes", [reader])
    menu = registry.menu()
    assert menu[-2] == STAND_IN
    read_ahead.clear()

    switched = switch(switched_off, True)

    assert switched.status_code == 200
    assert switched.json()["pictures"] == {
        "installed": True,
        "on": True,
        "generation": True,
        "editing": False,
    }
    turned_on = registry.menu()
    assert turned_on[-2]["function"]["name"] == "make_picture"
    assert turned_on[-2]["function"]["description"] == pictures.DESCRIPTION
    assert turned_on[-3]["function"]["name"] == "edit_picture"
    assert turned_on[:-3] + turned_on[-1:] == menu[:-2] + menu[-1:]
    until(lambda: read_ahead == [None], "the read-ahead after the switch")
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved["pictures_on"] is True

    assert switch(switched_off, False).json()["pictures"]["on"] is False

    assert registry.menu() == menu
    until(lambda: read_ahead == [None, None], "the read-ahead after the switch")
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved["pictures_on"] is False


def test_a_picture_asked_for_before_the_switch_is_off_is_still_drawn(
    client, model_server, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_PAUSE", "0.3")  # still drawing at the switch
    _, messages = picture_started(client, model_server)
    job = job_in(messages)
    assert job["state"] in ("waiting", "working")

    assert switch(client, False).status_code == 200

    assert job_of(client, job["id"])["state"] in ("waiting", "working")  # unfinished
    assert registry.menu()[-1] == STAND_IN
    assert ended(client, job["id"])["state"] == "done"


def test_the_qualities_are_kept_for_the_started_pictures_while_pictures_are_off(
    db, start, model_server, names, picture_engine, monkeypatch
):
    monkeypatch.setattr(pictures, "_qualities", {})  # as before any app
    quick = jobs.Worker(picture_engine.engine, db_path=db)
    with serving(db, picture_engine.engine):
        assert pictures._qualities == picture_engine.engine.qualities
        job, _ = quick.add("chat-1", "t1", FOX, "small", "quick")
        assert pictures._started(job) == (
            f'Started making a picture of "{FOX}" (small, quick). It appears in the '
            "chat when it is finished."
        )


def test_no_picture_switch_while_a_turn_runs(switched_off, db, model_server):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(switched_off)
    with switched_off.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": "summarise my week", "client_id": "c1"},
    ) as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        refused = switch(switched_off, True)
        stalled.finish()
        list(stream)
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    assert registry.menu()[-1] == STAND_IN
    assert not (db.parent / api.SETTINGS_FILE).exists()


# ---------- deleting a chat ----------


def test_deleting_a_chat_cancels_and_removes_its_jobs(
    client, model_server, db, monkeypatch, picture_engine
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    thread_id, first = picture_started(client, model_server)
    working = job_in(first)["id"]
    until(lambda: job_of(client, working)["step"] >= 1, "the engine to work")
    _, second = picture_started(
        client, model_server, thread_id=thread_id, client_id="c2"
    )
    waiting = job_in(second)["id"]

    gone = client.delete(f"/v0/threads/{thread_id}", params={"unsaved": "discard"})

    assert gone.status_code == 204
    assert jobs.of_thread(thread_id, db_path=db) == []
    for job_id in (working, waiting):
        assert client.get(f"/v0/jobs/{job_id}").status_code == 404
    [run] = runs_of(picture_engine)
    until(lambda: not alive(run["pid"]), "the engine to be stopped")
    time.sleep(0.5)
    assert len(runs_of(picture_engine)) == 1  # the waiting one was never drawn
    assert not (db.parent / "attachments" / thread_id).exists()


@pytest.mark.parametrize("delete", ["expired", "job_thread"])
def test_every_delete_that_removes_a_chats_files_removes_its_jobs(db, delete):
    if delete == "expired":
        thread_id = conversations.create_thread(db_path=db)
        with conversations.connect(db) as connection:
            connection.execute(
                "UPDATE conversations SET extracted_at = '2020-01-01', "
                "last_message_at = '2020-01-01' WHERE thread_id = ?",
                (thread_id,),
            )
        jobs.make(thread_id, "t1", FOX, "small", 8, db_path=db)
        assert conversations.delete_thread_content(
            thread_id, cutoff="2021-01-01", db_path=db
        )
    else:
        thread_id = conversations.create_thread(job_id="brief", db_path=db)
        with conversations.connect(db) as connection:
            connection.execute(
                "UPDATE conversations SET last_message_at = '2020-01-01' "
                "WHERE thread_id = ?",
                (thread_id,),
            )
        jobs.make(thread_id, "t1", FOX, "small", 8, db_path=db)
        assert conversations.delete_job_thread(
            thread_id, cutoff="2021-01-01", db_path=db
        )
    assert jobs.of_thread(thread_id, db_path=db) == []


# ---------- how the pictures are doing, as the model reads it ----------

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
PICTURE = f'Picture of "{FOX}" (small, normal)'


def a_job(started: float | None = None, **changes) -> jobs.Job:
    """A job of the chat ``chat-1``, working at step 0 of 8, begun `started` seconds
    before `NOW`, with any field changed."""
    job = jobs.Job(
        n=1,
        id="job-1",
        thread_id="chat-1",
        turn_id="t1",
        kind="picture",
        description=FOX,
        size="small",
        seed=7,
        state="working",
        step=0,
        steps=8,
        step_ends=(),
        made_at=(NOW - timedelta(minutes=5)).isoformat(),
        started_at=None
        if started is None
        else (NOW - timedelta(seconds=started)).isoformat(),
        ended_at=None,
        seconds=None,
        attachment_id=None,
        error=None,
    )
    return replace(job, **changes)


def said(job: jobs.Job, ahead: int = 0) -> str:
    """The line the model reads of `job` at `NOW`."""
    return pictures.line(job, ahead, NOW)


def test_a_working_picture_before_its_first_step_ends_is_on_step_one():
    assert said(a_job(started=9.4)) == (
        f"{PICTURE}: being drawn, on step 1 of 8, which also loads the picture model. "
        "It has been running for 9 s."
    )


def test_a_working_picture_after_one_step_says_what_that_step_took():
    job = a_job(started=24.6, step=1, step_ends=(21.2,))
    assert said(job) == (
        f"{PICTURE}: being drawn, on step 2 of 8 (1 finished). Step 1 took 21 s, as "
        "it also loads the picture model. Step 2 has been running for 3 s."
    )


def test_after_two_steps_the_second_is_said_on_its_own():
    job = a_job(started=28.0, step=2, step_ends=(21.0, 25.0))
    assert said(job) == (
        f"{PICTURE}: being drawn, on step 3 of 8 (2 finished). Step 1 took 21 s, as "
        "it also loads the picture model; step 2 took 4 s. Step 3 has been running "
        "for 3 s."
    )


def test_after_several_steps_the_average_leaves_the_first_out():
    # steps 2 to 4 took 4.1, 3.9 and 4.2 s: about 4 s each; the first took 21 s
    job = a_job(started=36.4, step=4, step_ends=(21.0, 25.1, 29.0, 33.2))
    assert said(job) == (
        f"{PICTURE}: being drawn, on step 5 of 8 (4 finished). Step 1 took 21 s, as "
        "it also loads the picture model; steps 2 to 4 took about 4 s each. Step 5 "
        "has been running for 3 s."
    )


def test_a_picture_whose_steps_are_all_finished_is_on_its_last_step():
    ends = (60.0, 64.0, 68.0, 72.0)
    job = a_job(started=75.0, step=4, steps=4, step_ends=ends)
    assert said(job) == (
        'Picture of "' + FOX + '" (small, quick): being drawn, on step 4 of 4: all its '
        "steps are finished, and the picture is being finished. Step 1 took 1 min, as "
        "it also loads the picture model; steps 2 to 4 took about 4 s each."
    )


@pytest.mark.parametrize(
    ("ahead", "line"),
    [
        (0, "waiting, and it is next."),
        (1, "waiting, behind 1 other picture."),
        (3, "waiting, behind 3 other pictures."),
    ],
)
def test_a_waiting_picture_says_how_many_are_ahead(ahead, line):
    assert said(a_job(state="waiting"), ahead) == f"{PICTURE}: {line}"


def test_an_ended_picture_says_how_it_ended():
    done = a_job(started=100.0, state="done", step=8, seconds=75.4)
    assert said(done) == f"{PICTURE}: done, it took 1 min 15 s. It is in the chat."
    failed = a_job(state="failed", error=jobs.NO_MEMORY)
    assert said(failed) == (
        f"{PICTURE}: failed. There was not enough memory to make the picture."
    )
    assert said(a_job(state="cancelled")) == f"{PICTURE}: cancelled."


def a_result(entry_id: int, turn_id: str, text: str) -> record.Entry:
    """A recorded result of `make_picture`."""
    payload = {
        "request_id": f"call_{entry_id}",
        "tool_name": "make_picture",
        "result": text,
        "trusted": True,
        "fence": None,
        "is_error": False,
        "ms": 3,
    }
    return record.Entry(entry_id, "chat-1", turn_id, "tool", payload, "")


def started(job: jobs.Job) -> str:
    return (
        f'Started making a picture of "{job.description}" ({job.size}, '
        f"{jobs.quality(job, QUALITIES)}). It appears in the chat when it is finished."
    )


def test_each_result_is_shown_as_its_own_job_is_and_one_with_no_job_as_recorded():
    one = a_job(n=1, id="job-1", state="done", seconds=40.0)
    two = a_job(n=2, id="job-2", state="waiting")  # the same picture, asked twice
    cat = a_job(n=3, id="job-3", turn_id="t2", description="a cat", state="cancelled")
    declined = "The user declined to run 'make_picture'."
    gone = started(a_job(turn_id="t3", description="an owl"))  # its job was removed
    results = [
        a_result(10, "t1", started(one)),
        a_result(11, "t1", started(two)),
        a_result(12, "t1", declined),
        a_result(20, "t2", started(cat)),
        a_result(30, "t3", gone),
    ]

    lines = pictures.shown(results, [(one, 0), (two, 1), (cat, 0)], NOW)

    assert lines == {
        10: f"{PICTURE}: done, it took 40 s. It is in the chat.",
        11: f"{PICTURE}: waiting, behind 1 other picture.",
        20: 'Picture of "a cat" (small, normal): cancelled.',
    }


def test_the_jobs_read_are_the_chats_with_those_ahead_of_each_waiting_one(db):
    def made(thread_id):
        return jobs.make(thread_id, "t1", FOX, "small", 8, db_path=db)[0].id

    first = made("chat-1")
    elsewhere = made("chat-2")  # another chat's, before ours in line
    working, waiting = made("chat-1"), made("chat-1")
    jobs.cancel(first, db_path=db)
    with jobs._connect(db) as connection:
        connection.execute(
            "UPDATE media_jobs SET state = 'working' WHERE id = ?", (working,)
        )

    found = jobs.with_ahead("chat-1", db_path=db)

    assert [(job.id, job.state, ahead) for job, ahead in found] == [
        (first, "cancelled", 0),
        (working, "working", 0),
        (waiting, "waiting", 2),  # the other chat's and the working one
    ]
    assert [job.id for job, _ in jobs.with_ahead("chat-2", db_path=db)] == [elsewhere]
    assert jobs.with_ahead("chat-3", db_path=db) == []


@pytest.fixture
def reads(monkeypatch):
    """The chats whose jobs were read for a request (`jobs.with_ahead`), in order."""
    read = []
    with_ahead = jobs.with_ahead

    def counted(thread_id, *, db_path):
        read.append(thread_id)
        return with_ahead(thread_id, db_path=db_path)

    monkeypatch.setattr(jobs, "with_ahead", counted)
    return read


def tool_messages(chat) -> list[str]:
    return [m["content"] for m in chat.json["messages"] if m["role"] == "tool"]


def user_messages(chat) -> list[str]:
    return [m["content"] for m in chat.json["messages"] if m["role"] == "user"]


def test_a_chat_without_a_started_picture_reads_no_job(client, model_server, reads):
    picture_started(client, model_server)  # another chat's picture
    reads.clear()
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply("It is 4."),
    )
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "what is 2+2?")
    idle(client, thread_id)
    assert reads == []
    assert user_messages(model_server.chats[-1]) == ["what is 2+2?"]


def test_a_started_pictures_result_is_shown_as_its_job_is_read_once_a_turn(
    client, model_server, db, reads
):
    thread_id, first = picture_started(client, model_server)
    done = jobs.get(ended(client, job_in(first)["id"])["id"], db_path=db)
    reads.clear()
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        asks_for("a cat"),
    )

    messages = whole_turn(client, thread_id, "how is my fox?", "c2")
    idle(client, thread_id)

    one, two = model_server.chats[-2:]
    line = pictures.line(done, 0, datetime.now(UTC))
    assert line.startswith(f"{PICTURE}: done, it took ")
    assert tool_messages(one) == [line]  # in place of the recorded sentence
    assert user_messages(one) == ["draw me a fox", "how is my fox?"]
    # one read for the turn: both of its calls show the same line
    assert reads == [thread_id]
    assert tool_messages(two)[0] == line
    # code's account of its own job: the turn has not read text written by others,
    # so the cat's card, asked as every picture is, carries no warning
    [asked] = [m["data"] for m in messages if m["event"] == "decision"]
    assert asked["warning"] is None
    # the record keeps the sentence it was given
    [kept, _] = [e for e in record.entries(thread_id, db_path=db) if e.kind == "tool"]
    assert kept.payload["result"] == started(done)


def test_a_picture_being_drawn_is_shown_on_its_step(
    client, model_server, db, monkeypatch
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")  # stops after its first step
    thread_id, first = picture_started(client, model_server)
    working = job_in(first)["id"]
    until(lambda: job_of(client, working)["step"] >= 1, "the first step")
    model_server.script(reply("It is on its way."))

    whole_turn(client, thread_id, "how is it going?", "c2")
    idle(client, thread_id)

    [shown] = tool_messages(model_server.chats[-1])
    assert shown.startswith(
        f"{PICTURE}: being drawn, on step 2 of 8 (1 finished). Step 1 took "
    )
    assert "Step 2 has been running for " in shown


def test_once_its_job_has_ended_the_request_begins_the_same_from_turn_to_turn(
    client, model_server, db
):
    thread_id, first = picture_started(client, model_server)
    ended(client, job_in(first)["id"])
    # A greeting deliberately omits tools. Compare two normal tool-enabled turns.
    model_server.script(reply("Small."), reply("You are welcome."))

    whole_turn(client, thread_id, "What size is the picture?", "c2")
    idle(client, thread_id)
    whole_turn(client, thread_id, "thanks", "c3")
    idle(client, thread_id)

    earlier, later = (chat.json["messages"] for chat in model_server.chats[-2:])
    assert json.dumps(later[: len(earlier)]) == json.dumps(earlier)
    assert len(later) == len(earlier) + 2  # the size reply, then "thanks"


def test_a_result_whose_job_is_gone_is_shown_as_recorded(client, model_server, db):
    thread_id, first = picture_started(client, model_server)
    ended(client, job_in(first)["id"])
    jobs.forget(thread_id, db_path=db)
    model_server.script(reply("Hello."))

    whole_turn(client, thread_id, "hi", "c2")
    idle(client, thread_id)

    recorded = (
        f'Started making a picture of "{FOX}" (small, normal). It appears in the chat '
        "when it is finished."
    )
    assert tool_messages(model_server.chats[-1]) == [recorded]


def test_the_read_ahead_shows_the_lines_the_next_turn_shows(client, model_server, db):
    thread_id, first = picture_started(client, model_server)
    ended(client, job_in(first)["id"])
    model_server.script(
        reply("Ok", done_reason="length", output_tokens=1), reply("Hello.")
    )

    assert READ_AHEAD(thread_id, settings=runs.settings(), db_path=db)
    whole_turn(client, thread_id, "What size is the picture?", "c2")
    idle(client, thread_id)

    ahead, turn = (chat.json["messages"] for chat in model_server.chats[-2:])
    assert tool_messages(model_server.chats[-2])[0].startswith(f"{PICTURE}: done")
    assert json.dumps(turn[: len(ahead)]) == json.dumps(ahead)
