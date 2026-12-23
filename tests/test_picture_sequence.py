"""One chat decision for a new picture and its first-frame video."""

from dataclasses import replace

import pytest
import test_edit_jobs
import test_pictures as chat
import test_video
from fake_model_server import final, tool_call
from fastapi.testclient import TestClient

from assistant import machine
from assistant.api import app as api
from assistant.conversations import record
from assistant.media import jobs
from assistant.tools import pictures, registry

db, names, start = chat.db, chat.names, chat.start
picture_engine, native = chat.picture_engine, test_edit_jobs.native
engine, ffmpeg = test_video.engine, test_video.ffmpeg

REQUEST = (
    "Please generate a small picture of a paper boat on a lake, "
    "then animate it for four seconds with ripples on the water."
)


def test_native_editor_remains_usable_when_generation_adapter_is_missing(
    db, start, model_server, names, native, monkeypatch
):
    monkeypatch.setattr(pictures, "_qualities", pictures._qualities)
    chat.switched_on(db)
    app = api.create_app(
        db_path=db,
        web_dist=db.parent / "no-dist",
        machine=machine.Machine(pictures=native),
    )
    with TestClient(app, base_url=chat.HERE) as client:
        assert client.get("/v0/features").json()["pictures"] == {
            "installed": True,
            "on": True,
            "generation": False,
            "editing": True,
        }
        assert "picture_quality" not in client.get("/v0/settings").json()
        assert (
            client.put("/v0/settings", json={"picture_quality": "quick"}).status_code
            == 422
        )
        assert "edit_picture" in registry.names()
        assert not {pictures.NAME, pictures.SEQUENCE}.intersection(registry.names())
        assert jobs._edit_steps(native, "Change the sky", ("photo",), None) == 40


@pytest.fixture
def paired(db, start, model_server, names, picture_engine, engine, ffmpeg, monkeypatch):
    # Exercise both real subprocess contracts with the test engines.
    monkeypatch.setattr(pictures, "_qualities", pictures._qualities)
    monkeypatch.setattr(jobs, "FFMPEG", ffmpeg.path)
    chat.switched_on(db)
    settings = machine.Machine(
        pictures=picture_engine.engine, video=replace(engine.video, lengths=(2, 4, 8))
    )
    app = api.create_app(db_path=db, web_dist=db.parent / "no-dist", machine=settings)
    with TestClient(app, base_url=chat.HERE) as client:
        yield client


def preview(client, thread, model_server):
    asked = {
        "description": "A paper boat on a lake",
        "motion": "Ripples on the water",
        "size": "small",
        "seconds": 4,
    }
    model_server.script(final(tool_calls=[tool_call(pictures.SEQUENCE, asked)]))
    messages = chat.whole_turn(client, thread, REQUEST)
    assert chat.events(messages) == ["turn", "decision", "done"]
    card = messages[-2]["data"]
    assert card["action"] == "Make and animate"
    rows = {row["label"]: row["value"] for row in card["rows"]}
    assert "boat" in rows["Picture"] and "animate" not in rows["Picture"]
    assert "Ripples" in rows["Motion"]
    assert [rows["Size"], rows["Quality"], rows["Length"]] == [
        "Small",
        "Normal",
        "4 seconds",
    ]
    assert chat.read_thread(client, thread)["turns"][-1]["jobs"] == []
    return card["request_id"]


def test_one_approval_runs_both_jobs_and_reopens_both_results(
    paired, db, engine, picture_engine, model_server
):
    thread = chat.new_thread(paired)
    request_id = preview(paired, thread, model_server)
    assert not test_video.runs(engine.log) and not chat.runs_of(picture_engine)
    messages = chat.answered(paired, thread, request_id, "yes")
    assert chat.events(messages).count("decision") == 0
    still, clip = [m["data"] for m in messages if m["event"] == "job"]
    assert clip["source_job_id"] == still["id"]
    assert "source_ids" not in clip and clip["length_s"] == 4
    picture = chat.ended(paired, still["id"])
    movie = chat.ended(paired, clip["id"])
    assert picture["state"] == movie["state"] == "done", (picture, movie)
    assert movie["source_ids"] == [picture["attachment"]["id"]]
    assert len(chat.runs_of(picture_engine)) == 1
    first = test_video.runs(engine.log)[0]["argv"]
    assert "--image" in first and "Ripples" in first[first.index("-p") + 1]
    [saved] = chat.read_thread(paired, thread)["turns"]
    assert saved["reply_attachments"] == [picture["attachment"], movie["attachment"]]
    assert [job["id"] for job in saved["jobs"]] == [still["id"], clip["id"]]
    [line] = pictures.result_lines(
        thread, record.entries(thread, db_path=db), db_path=db
    ).values()
    assert "Picture of" in line and "Video of" in line and line.count("done") == 2
    assert (
        paired.post(
            f"/v0/threads/{thread}/decisions/{request_id}", json={"answer": "yes"}
        ).status_code
        != 200
    )
    assert len(jobs.of_thread(thread, db_path=db)) == 2


def test_decline_never_queues_either_stage(paired, db, model_server):
    thread = chat.new_thread(paired)
    decision = preview(paired, thread, model_server)
    messages = chat.answered(paired, thread, decision, "no")
    assert "job" not in chat.events(messages) and not jobs.of_thread(thread, db_path=db)
    assert chat.glued(messages) == "Okay, I left it."


def test_switched_off_does_not_start_plain_video(paired, db, model_server):
    thread = chat.new_thread(paired)
    paired.put("/v0/features/pictures", json={"on": False}).raise_for_status()
    assert registry.get(pictures.SEQUENCE) is None
    model_server.script(final(tool_calls=[tool_call(pictures.NAME, {})]))
    assert chat.glued(chat.whole_turn(paired, thread, REQUEST)) == pictures.OFF
    assert not jobs.of_thread(thread, db_path=db)


def test_stale_sequence_approval_does_not_run_after_switch_off(
    paired, db, model_server
):
    thread = chat.new_thread(paired)
    request_id = preview(paired, thread, model_server)
    chat.idle(paired, thread)
    paired.put("/v0/features/pictures", json={"on": False}).raise_for_status()
    messages = chat.answered(paired, thread, request_id, "yes")
    assert "job" not in chat.events(messages) and not jobs.of_thread(thread, db_path=db)
    assert "verify both steps" in chat.glued(messages)
