"""Picture edits from chat, including the text-only model and approval boundary."""

import hashlib
from dataclasses import replace

import pytest
import test_pictures
from fake_model_server import final, tool_call

from assistant import machine
from assistant.agent import engine, picture_request
from assistant.conversations import attachments, record
from assistant.media import editing, jobs
from assistant.tools import edits, pictures, registry, videos

CHAT = "edit-test"
REGION = (0.2, 0.3, 0.6, 0.8)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "chat.db"


@pytest.fixture
def worker(tmp_path, db, monkeypatch):
    config = test_pictures.engine_at(tmp_path / "draw", tmp_path / "model")
    monkeypatch.setattr(pictures, "_qualities", config.qualities)
    worker = jobs.Worker(config, db_path=db)
    registry.install(pictures.SOURCE, pictures.tools(worker))
    try:
        yield worker
    finally:
        registry.remove(pictures.SOURCE)


def upload(db, chat=CHAT):
    saved = attachments.save(chat, test_pictures.PNG, db_path=db)
    return {k: saved[k] for k in ("id", "kind", "media_type")}


def ask(db, text, *images, **kwargs):
    return list(
        engine.run_turn(
            CHAT, text, attachments=images, surface="web", db_path=db, **kwargs
        )
    )[-1]


def accept(db, pause, yes=True):
    return list(
        engine.resolve_approval(CHAT, pause.data["request_id"], yes, db_path=db)
    )


def native(worker, monkeypatch):
    edit = machine.Edit(worker.engine.command, worker.engine.model, "base", 8, ())
    monkeypatch.setattr(worker, "engine", replace(worker.engine, edit=edit))
    monkeypatch.setattr(editing, "ready", lambda _: True)


def test_chat_to_worker_and_follow_up_bind_the_last_result(db, worker, model_server):
    source = upload(db)
    request = "Please rotate this photo 90 degrees"
    pause = ask(db, request, source)
    assert (pause.kind, pause.text) == ("approval_request", edits.NAME)
    assert pause.data["args"] == {"instruction": request}
    assert pause.data["decision"]["source_ids"] == [source["id"]]
    assert pause.data["decision"]["rows"][0]["value"] == request
    assert not jobs.of_thread(CHAT, db_path=db)
    digest = hashlib.sha256(test_pictures.PNG).hexdigest()
    assert digest not in str(pause.data)
    assert digest not in str(engine.turns(CHAT, db_path=db))
    assert (
        engine.pending_approval(CHAT, db_path=db)["decision"] == pause.data["decision"]
    )
    approved = accept(db, pause)
    assert any(e.kind == "job" for e in approved)
    with pytest.raises(engine.ApprovalError):
        accept(db, pause)
    [queued] = jobs.of_thread(CHAT, db_path=db)
    assert queued.source_hashes == (digest,)
    worker.start()
    try:
        test_pictures.until(
            lambda: jobs.get(queued.id, db_path=db).state not in jobs.UNFINISHED,
            "local edit",
        )
    finally:
        worker.stop()
    made = jobs.get(queued.id, db_path=db)
    assert made.state == "done"
    assert made.attachment_id != source["id"]
    assert attachments.read(CHAT, source["id"], db_path=db)[0] == test_pictures.PNG
    entries = record.entries(CHAT, db_path=db)
    [line] = pictures.result_lines(CHAT, entries, db_path=db).values()
    assert "Picture edit" in line and "done" in line
    follow = ask(db, "a little darker")
    assert follow.data["decision"]["source_ids"] == [made.attachment_id]
    refused = accept(db, follow, yes=False)
    assert "unchanged" in refused[-1].text
    assert len(jobs.of_thread(CHAT, db_path=db)) == 1
    original = ask(db, "warmer", source, edit=True)
    assert original.data["decision"]["source_ids"] == [source["id"]]
    assert not model_server.chats


def test_changing_source_after_the_question_invalidates_approval(
    db, worker, model_server
):
    source = upload(db)
    pause = ask(db, "make it black and white", source)
    path = db.parent / attachments.FOLDER / CHAT / source["id"]
    path.write_bytes(test_pictures.PNG + b"more")
    failed = accept(db, pause)
    assert "verify" in failed[-1].text
    assert not jobs.of_thread(CHAT, db_path=db)
    assert not engine.pending_approval(CHAT, db_path=db)
    assert not model_server.chats


def test_explicit_region_and_multiple_references_survive_resume(
    db, worker, monkeypatch, model_server
):
    native(worker, monkeypatch)
    images = [upload(db), upload(db)]
    ids = [a["id"] for a in images]
    text = "Use the second picture’s pattern on the chair"
    pause = ask(db, text, *images, edit=True, region=REGION)
    assert pause.data["decision"]["source_ids"] == ids
    assert pause.data["decision"]["region"] == list(REGION)
    [saved] = engine.turns(CHAT, db_path=db)
    assert saved["edit"] and saved["region"] == list(REGION)
    assert saved["parts"][0]["decision"] == pause.data["decision"]
    accept(db, pause)
    [made] = jobs.of_thread(CHAT, db_path=db)
    assert list(made.source_ids) == ids and made.region == REGION
    assert made.description == text
    assert "still in progress" in ask(db, "make it warmer").text
    assert not model_server.chats


def test_a_new_picture_and_an_edited_picture_are_both_valid_sources(
    db, worker, model_server
):
    record.append_user(CHAT, "previous", "Draw a fox", surface="web", db_path=db)
    picture, _ = worker.add(CHAT, "previous", "fox", "small", "quick")
    job = jobs._take(picture.id, db)
    worker._keep(job, test_pictures.PNG, 1)
    generated = jobs.get(job.id, db_path=db)
    pause = ask(db, "Flip it horizontally")
    assert pause.data["decision"]["source_ids"] == [generated.attachment_id]
    assert not model_server.chats


def test_missing_or_ambiguous_sources_and_switch_never_regenerate(
    db, worker, model_server
):
    other = upload(db, "other-chat")
    assert ask(db, "rotate it 90 degrees", other).text == edits.SELECT
    images = [upload(db), upload(db)]
    assert ask(db, "crop square", *images).text == edits.AMBIGUOUS
    assert ask(db, "remove the fence", images[0]).text == editing.UNAVAILABLE
    registry.swap(pictures.SOURCE, pictures.switched_off())
    assert ask(db, "crop square", images[0]).text == pictures.OFF
    assert not model_server.chats
    assert not jobs.of_thread(CHAT, db_path=db)


def test_model_can_request_an_edit_but_cannot_name_a_source(db, worker, model_server):
    image = upload(db)
    record.append_user(
        CHAT, "prior", "my photo", attachments=[image], surface="web", db_path=db
    )
    model_server.script(
        final(tool_calls=[tool_call(edits.NAME, {"instruction": "sharpen"})])
    )
    pause = ask(db, "Crisper, perhaps?")
    assert pause.data["decision"]["source_ids"] == [image["id"]]
    assert registry.check(edits.NAME, {"instruction": "sharpen", "path": "x"})
    assert registry.check(edits.NAME, {"instruction": "sharpen", "source_ids": ["x"]})


def test_ordinary_picture_questions_and_restricted_scopes_still_need_vision(
    db, worker, model_server, monkeypatch
):
    monkeypatch.setattr(engine.gateway, "takes", lambda *a, **kw: [])
    monkeypatch.setattr(engine.gateway, "describe_models", lambda **kw: [])
    image = upload(db)
    for prompt, scope in [
        ("What's in this picture?", None),
        ("How do I remove the background?", None),
        ("make it warmer", ()),
        ("Add this to my calendar", None),
    ]:
        done = ask(db, prompt, image, settings=replace(engine.DEFAULTS, tools=scope))
        assert done.kind == "done" and "can't see pictures" in done.text
    assert not jobs.of_thread(CHAT, db_path=db)


@pytest.mark.parametrize(
    "text",
    [
        "Can you make my jacket navy blue?",
        "Remove the person in the background",
        "Please rotate this 90 degrees",
        "Make it a little brighter",
        "Slightly darker",
        "Replace the sky with a sunset",
    ],
)
def test_direct_edits_with_or_without_new_upload(text):
    assert picture_request.direct(text, attached=True)
    assert picture_request.direct(text, attached=False)


@pytest.fixture
def video(worker, tmp_path, monkeypatch):
    config = machine.Video(
        python=tmp_path / "fake-video",
        model=tmp_path,
        width=64,
        height=48,
        fps=8,
        piece_seconds=4,
        carry_frames=9,
        lengths=(4, 8, 15, 30),
    )
    monkeypatch.setattr(worker, "video", config)
    registry.install(videos.SOURCE, videos.tools(worker))
    try:
        yield worker
    finally:
        registry.remove(videos.SOURCE)


@pytest.mark.parametrize(
    "prompt,explicit,seconds",
    [
        ("Make a 4 second video from this image.", False, 4),
        ("Animate this for eight seconds.", False, 8),
        ("Create an 8-second video from this photo.", False, 8),
        ("Bring this photo to life", False, 4),
        ("Make the water sparkle and slowly zoom out.", True, 4),
        ("Drifting clouds, 15s", True, 15),
    ],
)
def test_animation_first_frame_is_bound_before_any_video_starts(
    db, video, prompt, explicit, seconds, model_server
):
    image = upload(db)
    pause = ask(db, prompt, image, animate=explicit)
    assert (pause.kind, pause.text) == ("approval_request", edits.ANIMATE)
    card = pause.data["decision"]
    assert card["kind"] == "video" and card["source_ids"] == [image["id"]]
    assert [row["value"] for row in card["rows"]] == [prompt, f"{seconds} seconds"]
    [saved] = engine.turns(CHAT, db_path=db)
    assert saved.get("animate", False) is explicit
    assert not jobs.of_thread(CHAT, db_path=db)
    accept(db, pause)
    [job] = jobs.of_thread(CHAT, db_path=db)
    assert job.kind == jobs.VIDEO and job.size == str(seconds)
    assert job.source_ids == (image["id"],)
    assert job.source_hashes == (hashlib.sha256(test_pictures.PNG).hexdigest(),)
    [line] = pictures.result_lines(
        CHAT, record.entries(CHAT, db_path=db), db_path=db
    ).values()
    assert "Video" in line and "waiting" in line
    assert not model_server.chats


def test_animate_previous_result_requires_single_unchanged_source(
    db, video, model_server
):
    assert ask(db, "animate this").text == edits.SELECT_FRAME
    assert ask(db, "animate the picture").text == edits.SELECT_FRAME
    assert ask(db, "animate this", upload(db), upload(db)).text == edits.SELECT_FRAME
    assert "first frame" in ask(db, "animate this", upload(db, "other-chat")).text
    record.append_user(CHAT, "fox", "Draw me a fox", surface="web", db_path=db)
    picture, _ = video.add(CHAT, "fox", "fox", "small", "quick")
    video._keep(jobs._take(picture.id, db), test_pictures.PNG, 1)
    image = jobs.get(picture.id, db_path=db).attachment_id
    pause = ask(db, "Animate this")
    assert pause.data["decision"]["source_ids"] == [image]
    attachments.discard(CHAT, image, db_path=db)
    assert "verify" in accept(db, pause)[-1].text
    assert len(jobs.of_thread(CHAT, db_path=db)) == 1
    assert not model_server.chats


def test_motion_blur_is_an_edit_instead_of_a_video():
    prompt = "Add motion blur to this image"
    assert picture_request.direct(prompt, attached=True)
    assert not picture_request.animation(prompt, attached=True)


def test_plain_video_uses_generation_and_its_normal_duration(db, video, model_server):
    model_server.script(
        final(tool_calls=[tool_call("make_video", {"description": "A wave."})])
    )
    pause = ask(db, "Make a video of waves.")
    assert (pause.kind, pause.text) == ("approval_request", videos.NAME)
    assert "source_ids" not in pause.data["decision"]
    assert pause.data["decision"]["rows"][1]["value"] == "15 seconds"
    assert edits.ANIMATE not in {
        t["function"]["name"] for t in model_server.chats[0].json["tools"]
    }
    accept(db, pause)
    [job] = jobs.of_thread(CHAT, db_path=db)
    assert job.kind == jobs.VIDEO and not job.source_ids


@pytest.mark.parametrize("name", [edits.NAME, edits.ANIMATE])
def test_no_unbounded_prompt_or_model_chosen_attachment(video, name):
    assert registry.check(name, {"instruction": "a" * 4000}) is None
    assert registry.check(name, {"instruction": "a" * 4001})
    assert registry.check(name, {"instruction": "test", "source_ids": ["x"]})
